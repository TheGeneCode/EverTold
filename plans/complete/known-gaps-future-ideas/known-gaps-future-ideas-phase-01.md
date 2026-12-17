## Phase Context
Phase 1 of 2. Nothing has been built yet. This phase adds the server half: a per-person
`resync_rev` marker, the `pull` protocol fields `resync_ok` (in) and `journal_ids` /
`resync` (out), the call sites that mark a person whose reach changed, and a 409 on
renaming a revoked device. It is safe to deploy alone: no current client sends
`resync_ok`, so no client ever sees a resync page. Design rationale:
`plans/known-gaps-future-ideas/strategy-known-gaps-future-ideas.md`.
Sized for one `/implement-plan` session; if interrupted, re-run `/implement-plan <this file>`
and it resumes from its checkpoint.

# Plan: Server — reach-change resync, reachable journals, revoked-device guard

## Context
A Steward's change to grants, group membership, a deleted group or a journal's default
group changes who may read existing entries, but never touches an `Entry` row. `pull`
pages by `rev`, so affected clients are never told. Re-stamping entries was rejected: it
cannot reach a revoked person (their journal leaves `_reachable_journal_ids`), and it turns
offline Journaler edits into conflict copies. This phase marks the affected *person*
instead, and lets an opted-in client restart its pull from 0.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Rev counter | `from evertold.sync.revision import next_rev` (`backend/src/evertold/sync/revision.py`) |
| Pull sweep + partition | `backend/src/evertold/sync/service.py::pull` (lines ~125-345), `_reachable_journal_ids` (lines 44-55), `PullPage` (lines 109-122) |
| Pull wire schema | `backend/src/evertold/api/schemas/sync.py::SyncPullIn` (line 27), `SyncPullOut` (line 34) |
| Pull endpoint | `backend/src/evertold/api/sync.py::pull` (lines 50-70) |
| Reach-changing writes | `backend/src/evertold/people/service.py`: `grant_viewer` (345), `restore_person` (506), `delete_audience` (840), `set_audience_members` (866), `set_default_audience` (924) |
| Device rename | `people/service.py::rename_device` (773); error classes at lines 52-92; HTTP map `backend/src/evertold/main.py::_ERROR_MAP` (~line 80-99) |
| Models | `from evertold.models import Audience, AudienceMember, EntryShare, Grant, Journal, Person` |
| Test factories | `backend/tests/factories.py`: `make_person`, `make_journal`, `make_grant`, `make_audience(session, journal, members, *, name, default)`, `make_entry(session, journal, *, status, visibility, ...)`, `login_as` |
| Precedent tests | `backend/tests/test_sync_api.py::test_pull_gives_a_viewer_an_entry_widened_to_them_without_the_visibility_changing` (~line 1028), `owned` fixture (~line 27) |
| Migration precedent | `backend/alembic/versions/f3a9c1d84b27_add_prompt_fanout_provenance.py`; current head `f8ba13a686c8` |

## Approach
A new leaf module, `sync/reach.py`, owns three things: the reachable-journals query
(moved, not copied, from `sync/service.py`), the `mark_reach_changed` write, and the
`resync_rev_of` read. `people/service.py` calls `mark_reach_changed` only where membership
*actually* changed and the change can affect an entry. A group that is neither a default
nor named in any `EntryShare` reaches nothing, so editing it resyncs nobody. `pull` gains
the opt-in branch and a final-page cursor floor, and always reports `journal_ids`.
`revoke_viewer` deliberately does not mark: the journal leaves `journal_ids`, and the
client prunes it in phase 2. `people/service.py` is 937 lines and ends near ~965 after
this phase, under the 1000-line cap. All new query logic therefore lives in `sync/reach.py`.

## Implementation Steps
**Model profile:** 1 opus · 4 sonnet · 0 haiku

### Step 1 — Migration + model column
**Model:** sonnet — mechanical, the migration drift test catches a mismatch.
- `backend/src/evertold/models/people.py`, class `Person`: add
  ```python
  # The rev at which this person's reach (what they may read) last changed outside any synced
  # row: a grant given, a group joined or left, a default group swapped. `pull` restarts an
  # opted-in client whose cursor predates it. See `sync/reach.py`.
  resync_rev: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
  ```
  (import `BigInteger` from `sqlalchemy` if the file does not already. Match how the file imports `sa`).
- Generate `cd backend && uv run alembic revision -m "add person resync_rev"` (down_revision
  must read `f8ba13a686c8`). Body:
  - `upgrade()`: `op.add_column("person", sa.Column("resync_rev", sa.BigInteger(), nullable=False, server_default="0"))`
  - `downgrade()`: `with op.batch_alter_table("person") as batch: batch.drop_column("resync_rev")`
  Reversible, no data loss (the column is a hint, and 0 means "never changed").

### Step 2 — `sync/reach.py` and the `pull` protocol
**Model:** opus — cursor-floor safety and snapshot ordering are silent-failure invariants.

Create `c:\Users\localuser\dev\evertold\backend\src\evertold\sync\reach.py`:
```python
"""Reach: which journals a person can get to, and the marker that tells a client its mirror
predates a change to what that person may read.

Grants, group memberships and a journal's default group decide visibility
(`journals/visibility.py::visible_entry_filter`) without living on any synced row, so a change
to them moves no `rev` and `pull` — which pages by `rev` — never tells the affected client.
Re-stamping the affected entries was rejected: it cannot reach a person whose grant was revoked
(their journal leaves the sweep), and moving an entry's `rev` turns a Journaler's queued offline
edit into a conflict copy (`sync/service.py::_apply_one`). So the *person* is marked instead,
and their opted-in client restarts its pull from 0 — a sweep that already sends every row they
may now read and tombstones every published row they no longer may.
"""
from collections.abc import Iterable
import sqlalchemy as sa
from sqlalchemy.orm import Session
from evertold.models import Audience, EntryShare, Grant, Journal, Person
from evertold.sync.revision import next_rev
```
Functions (type hints on all):
1. `reachable_journals_select(person_id: str) -> sa.Select[tuple[str]]`: the exact
   select currently in `sync/service.py::_reachable_journal_ids` (lines 50-54) *without*
   `.scalar_subquery()`. Move its docstring rationale here.
2. `reachable_journal_ids(session: Session, person_id: str) -> list[str]`:
   `sorted(set(session.execute(reachable_journals_select(person_id)).scalars()))`.
3. `mark_reach_changed(session: Session, person_ids: Iterable[str]) -> None`:
   `ids = sorted(set(person_ids))`; return if empty. Otherwise `rev = next_rev(session)` (one
   rev for the whole batch) and
   `session.execute(sa.update(Person).where(Person.id.in_(ids)).values(resync_rev=rev))`. No
   commit, because the caller's transaction owns it, so the marker commits or rolls back with
   the membership change itself.
4. `audience_reaches_entries(session: Session, audience: Audience) -> bool`: True if
   `session.get(Journal, audience.journal_id).default_audience_id == audience.id`, or an
   `EntryShare` row has `audience_id == audience.id` (`sa.select(EntryShare.id).where(...).limit(1)`).
   Docstring: a group that is neither reaches no entry, so changing it resyncs nobody.
5. `audience_member_person_ids(session: Session, audience_id: str) -> list[str]`: *every*
   `AudienceMember.person_id` for the audience, removed people included (unlike
   `people/service.py::audience_member_ids`, which hides them for the roster screen). Import
   `AudienceMember` too.
6. `resync_rev_of(session: Session, person_id: str) -> int`:
   `session.execute(sa.select(Person.resync_rev).where(Person.id == person_id)).scalar_one()`.

Edit `c:\Users\localuser\dev\evertold\backend\src\evertold\sync\service.py`:
- `_reachable_journal_ids(person_id)` body becomes
  `return reachable_journals_select(person_id).scalar_subquery()` (import from
  `evertold.sync.reach`; keep the function, it has 3 call sites).
- `PullPage`: append two fields **with defaults, after `has_more`**:
  `journal_ids: list[str] = field(default_factory=list)` and `resync: bool = False`
  (`from dataclasses import dataclass, field`). Convert the empty-page positional
  `PullPage([], [], [], [], [], [], [], [], cursor, False)` to keyword arguments.
- `pull(session, person_id, *, cursor=0, limit=200, resync_ok: bool = False)`. At the very
  top, **before** any sweep query:
  ```python
  # Read the marker before sweeping. A rev below it was drawn by a write transaction that
  # committed before the marker's own (SQLite has one writer, and the counter UPDATE holds the
  # write lock to commit), so every row it could hide is already visible to the sweep below.
  floor = resync_rev_of(session, person_id) if resync_ok else 0
  journal_ids = reachable_journal_ids(session, person_id)
  if 0 < cursor < floor:
      return PullPage(entries=[], ..., new_cursor=0, has_more=False,
                      journal_ids=journal_ids, resync=True)
  ```
  `has_more=False` on the resync page is deliberate: a client that misreads `resync` stops
  instead of spinning.
- Empty page (`if not page:`): `new_cursor=max(cursor, floor)`, `journal_ids=journal_ids`.
- After `has_more` / `new_cursor` are computed: `if not has_more: new_cursor = max(new_cursor, floor)`.
  Comment: `floor` belongs to no row. Without this, a client paging up from 0 would finish
  below it and be told to resync again forever. Lifting the cursor to it is safe only on a
  final page, where the sweep returned every in-scope row above `cursor`. `floor` is 0 when
  `resync_ok` is false, so an old client's cursor is never lifted past a marker it never
  honoured.
- Pass `journal_ids=journal_ids` in the final `PullPage(...)` return. Append one paragraph to
  `pull`'s docstring describing `resync_ok` / `resync` / `journal_ids`, pointing at `sync/reach.py`.

Edit `c:\Users\localuser\dev\evertold\backend\src\evertold\api\schemas\sync.py`:
- `SyncPullIn`: `resync_ok: bool = False`, with this comment: a client that can reset its
  cursor says so. Without it the server never sends `resync`, because an older client would
  drop the `new_cursor: 0` page as stale and never advance.
- `SyncPullOut`: `journal_ids: list[str]` (comment: every journal the caller can reach at
  pull time; the client prunes mirror rows from any journal not listed) and `resync: bool`.

Edit `c:\Users\localuser\dev\evertold\backend\src\evertold\api\sync.py::pull`: pass
`resync_ok=payload.resync_ok`, and set `journal_ids=page.journal_ids, resync=page.resync` on
the response.

### Step 3 — Mark the people whose reach changed
**Model:** sonnet — five small, fully specified call sites.
`c:\Users\localuser\dev\evertold\backend\src\evertold\people\service.py`. Import
`from evertold.sync.reach import audience_member_person_ids, audience_reaches_entries, mark_reach_changed`.
- `grant_viewer`: track `added_audiences: list[Audience]` for memberships actually created.
  Before `session.flush()`:
  `if existing_grant is None or any(audience_reaches_entries(session, a) for a in added_audiences): mark_reach_changed(session, [person_id])`.
  A new grant always marks, because a direct `EntryShare` naming them may now resolve. A
  claim-path top-up that creates nothing marks nobody. Fetch each added `Audience` with
  `get_audience` (already validated by `_require_audiences_of`).
- `restore_person`: after `person.removed_at = None`, `mark_reach_changed(session, [person_id])`
  (while removed, `set_audience_members` skipped them, so their mirror can be behind in ways
  no other mark caught).
- `delete_audience`: before the two `sa.delete` statements,
  `if audience_shared_entry_count(session, audience_id) > 0: mark_reach_changed(session, audience_member_person_ids(session, audience_id))`.
  The default case already raises above.
- `set_audience_members`: compute `removed = current.keys() - wanted` and
  `added = wanted - current.keys()` (reuse in the existing loops). Before commit:
  `if (added or removed) and audience_reaches_entries(session, audience): mark_reach_changed(session, added | removed)`.
- `set_default_audience`: capture `old = journal.default_audience_id`. If `old != audience_id`,
  mark the **symmetric difference** of `audience_member_person_ids` of `old` and `audience_id`
  (skip a `None` side). People in both groups keep standing access, so they need no resync.
- `revoke_viewer`: **no mark**. Add one bullet to its docstring: the journal leaves the
  person's `pull` `journal_ids`, and the client prunes its rows (re-stamping could not reach
  them, see `sync/reach.py`).

### Step 4 — Refuse renaming a revoked device
**Model:** sonnet — small, matches existing error-map pattern.
- `people/service.py`: add `class DeviceRevokedError(Exception): """Refusing to rename a device that has already been signed out."""`
  next to the other error classes. In `rename_device`, after `get_device`:
  `if device.revoked_at is not None: raise DeviceRevokedError("That device is already signed out, so its name can't be changed.")`.
  Docstring line: the admin page already lists revoked devices read-only. The API matches
  so it cannot do what the UI hides (decision recorded 2026-12-17).
- `backend/src/evertold/main.py`: import it and add
  `(DeviceRevokedError, 409, "That device is already signed out, so its name can't be changed.")` to `_ERROR_MAP`.

### Step 5 — Backend tests
**Model:** sonnet — from the Tests table, against named factories.
New `c:\Users\localuser\dev\evertold\backend\tests\test_sync_reach.py` (own `owned` fixture
copied from `test_sync_api.py` lines 21-34, plus local `_pull(client, **body)` helper). Pure
`sync/reach.py` cells use `db_session` with no `client`. Endpoint cases keep one test per
branch. Add the device test to `backend/tests/test_admin_api.py` next to
`test_rename_device_for_a_nonexistent_device_is_404`.

## Tests
| Test name | Setup | Expected |
|---|---|---|
| `test_mark_reach_changed_draws_one_rev_for_the_batch` | `db_session`, two persons | both `resync_rev` equal, > 0, == counter value |
| `test_mark_reach_changed_with_no_people_draws_nothing` | empty list | `rev_counter.value` unchanged |
| `test_audience_reaches_entries_only_when_default_or_shared` | plain group / default group / group named in an `EntryShare` | False / True / True |
| `test_set_members_on_an_unshared_group_marks_nobody` | non-default group, no shares, add a granted viewer via service | viewer `resync_rev == 0` |
| `test_viewer_removed_from_default_group_resyncs_and_loses_standing_entry` | journaler + viewer in default group, published standing entry; viewer pulls (`resync_ok=True`) to cursor C; Steward `set_audience_members` without viewer | viewer pull at C → `resync is True`, `new_cursor == 0`, no rows; pull at 0 → entry in `entry_tombstones`; final `new_cursor >= resync_rev` |
| `test_viewer_added_to_default_group_receives_older_entries` | entry published *before* viewer joins; viewer cursor past it; add to group | resync, then pull from 0 returns the entry |
| `test_resync_does_not_repeat_after_a_full_repull` | after the resync above, pull again with the returned cursor | `resync is False` |
| `test_pull_without_resync_ok_never_resyncs_nor_lifts_cursor` | marked viewer, `resync_ok` omitted | normal page, `resync is False`, `new_cursor` not lifted to `resync_rev` |
| `test_set_default_audience_marks_only_the_symmetric_difference` | groups A{x,y}, B{y,z}, default A → B | x and z marked; y `resync_rev == 0` |
| `test_delete_shared_group_marks_its_members` | custom entry shared to group G{v}; delete G | v marked |
| `test_grant_top_up_that_creates_nothing_marks_nobody` | `grant_viewer` twice with same audiences | second call leaves `resync_rev` unchanged |
| `test_pull_reports_reachable_journal_ids_and_drops_revoked` | viewer granted on journal J; `revoke_viewer` | before: `journal_ids == [J]`; after: `[]` (and the viewer's own journal if any) |
| `test_journaler_entry_rev_unchanged_by_group_edit` | journaler entry rev R; Steward edits default group | entry `rev == R` (no conflict-copy hazard) |
| `test_rename_revoked_device_is_409` (in `test_admin_api.py`) | revoke a device via `DELETE`, then `PATCH` its label | 409, detail text above, label unchanged in DB |

## Verification
- `just check-fast` (runs ruff + the full backend unit tier, including the migration drift
  check `test_migrations.py::test_migration_matches_metadata`, and the frontend unit tier).
- Narrow loop while building: `cd backend && uv run pytest tests/test_sync_reach.py tests/test_admin_api.py tests/test_sync_api.py -q`.
- Migration reversibility is covered by the existing
  `test_migrations.py::test_downgrade_then_upgrade_round_trips` and
  `::test_downgrade_then_upgrade_round_trips_with_real_rows` (both run in `check-fast`), so no
  manual alembic run is needed.
