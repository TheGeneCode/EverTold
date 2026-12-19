## Phase Context
Phase 1 of 2. Nothing exists yet. This phase makes the backend return an entry's current share
targets (`audience_ids`, `person_ids`) **to the journal's writer only**, on every entry route and on
sync pull/push. It also lets a re-save keep share rows that name a person whose grant was revoked.
Strategy and decisions: `plans/entry-api-share-targets/strategy-entry-api-share-targets.md`.
Sized for one `/implement-plan` session; if interrupted, re-run `/implement-plan <this file>`. It
resumes from its checkpoint.

# Plan: Backend — writer-scoped share targets on EntryOut

## Context
`EntryOut` (`backend/src/evertold/api/schemas/entries.py`) carries `visibility` but no share list.
So the writer's picker cannot show who a `custom` entry is shared with, and a re-pick replaces the
list wholesale. `EntryOut` also goes to every Viewer through `POST /api/sync/pull`, so the new fields
must be disclosed only to the journal's writer. Without that, a Viewer would learn who else can read
a memory.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Caller-scoped serializer pattern | `backend/src/evertold/api/schemas/prompts.py::PromptOut.for_reader` |
| Journals the caller writes | `from evertold.journals.visibility import journals_written_by` → `frozenset[str]` |
| Share write path + validation | `backend/src/evertold/journals/service.py::set_visibility` (line ~381), `_validate_share_targets` (line ~344) |
| Share row model | `from evertold.models import EntryShare` (`entry_id`, `audience_id: str \| None`, `person_id: str \| None`, XOR constraint) |
| Entry routes | `backend/src/evertold/api/entries.py` |
| Sync routes | `backend/src/evertold/api/sync.py` (`pull`, `push`; both already compute `own = journals_written_by(...)`) |
| Test factories | `backend/tests/factories.py`: `make_person`, `make_journal`, `make_grant`, `make_audience`, `make_prompt`, `make_entry`, `login_as` |
| Revoke helper | `from evertold.people.service import revoke_viewer` (`revoke_viewer(session, *, journal_id, person_id)`) |
| Error mapping | `InvalidShareTargetError` → HTTP 400 (`backend/src/evertold/main.py:89`) |

## Approach
Add a batch lookup `share_targets_for(session, entry_ids)` in the journals service. Add a tiny
api-layer helper (`api/entry_out.py`) that, given the caller's written-journal set, looks targets up
**only** for entries in those journals and builds `EntryOut.for_reader(entry, shares=...)`. Every
`EntryOut` construction in `api/entries.py` and `api/sync.py` goes through that helper. The new
fields default to `None`, so any path that bypasses it discloses nothing (fail closed). An ORM
relationship on `Entry` was rejected. Sessions use `expire_on_commit=False`, so a relationship
eager-loaded before `set_visibility`'s Core `DELETE` would echo stale targets in the PUT response.
The query runs after commit and cannot go stale. Separately, `set_visibility` stops re-validating
person ids that already have a share row on the entry, so inert shares survive a re-save.

## Implementation Steps
**Model profile:** 1 opus · 6 sonnet · 0 haiku

### Step 1 — `share_targets_for` batch lookup
**Model:** sonnet — small, well-specified query with a unit test backstop.

`backend/src/evertold/journals/service.py`. Add `from collections.abc import Collection` if not
already imported, plus `from dataclasses import dataclass` if absent. Place this just above
`_validate_share_targets`:

```python
@dataclass(frozen=True)
class ShareTargets:
    """Who a `custom` entry is shared with: the rows of `entry_share`, split by kind.

    Sorted tuples so the wire order is deterministic (tests and the client's set-equality checks
    do not depend on insertion order).
    """

    audience_ids: tuple[str, ...] = ()
    person_ids: tuple[str, ...] = ()


def share_targets_for(session: Session, entry_ids: Collection[str]) -> dict[str, ShareTargets]:
    """Current share targets for each requested entry, in one query.

    Every requested id gets a key, so an entry with no share rows maps to an empty
    `ShareTargets` rather than being missing. Performs no visibility check: callers must
    only pass entries the caller writes (`api/entry_out.py` enforces that). Share
    targets are writer-only information.
    """
    if not entry_ids:
        return {}
    audiences: dict[str, list[str]] = {entry_id: [] for entry_id in entry_ids}
    people: dict[str, list[str]] = {entry_id: [] for entry_id in entry_ids}
    rows = session.execute(
        sa.select(EntryShare.entry_id, EntryShare.audience_id, EntryShare.person_id).where(
            EntryShare.entry_id.in_(list(entry_ids))
        )
    ).all()
    for entry_id, audience_id, share_person_id in rows:
        if audience_id is not None:
            audiences[entry_id].append(audience_id)
        if share_person_id is not None:
            people[entry_id].append(share_person_id)
    return {
        entry_id: ShareTargets(tuple(sorted(audiences[entry_id])), tuple(sorted(people[entry_id])))
        for entry_id in entry_ids
    }
```

### Step 2 — `set_visibility` preserves inert person shares
**Model:** opus — authorization-boundary change to share validation (who may be named on a memory).

File: `backend/src/evertold/journals/service.py`, function `set_visibility(session, person_id,
entry_id, *, visibility, audience_ids=None, person_ids=None) -> Entry` (line ~381). The sync push
path (`backend/src/evertold/sync/service.py`, `set_visibility` branch near line 953) calls the same
function, so both paths get the change.

Current order: `_require_writable_entry` → non-custom guard → `_validate_share_targets(session,
entry, audience_ids, person_ids)` → compute `existing_targets` (a `set[tuple[str | None, str |
None]]` read from `EntryShare` rows) → delete → re-add.

Change:
1. Move the `existing_targets = {...}` computation so it runs **before** validation (immediately
   after the non-custom `InvalidShareTargetError` guard). Do not change the expression itself.
2. Replace the `_validate_share_targets(...)` call with:
   ```python
   # A person already named on this entry is not re-checked for a grant. `revoke_viewer`
   # deliberately keeps their share row ("a later re-grant is expected to restore" the
   # elder's choice), and the writer's picker now pre-ticks it from `EntryOut.person_ids`.
   # Re-validating would turn every re-save of that list into a 400. Keeping a row that
   # already exists grants nothing new: `visible_entry_filter` still requires a live grant.
   # Newly named people are validated as before. Audiences need no carve-out:
   # `delete_audience` removes their share rows, so an existing audience row is always
   # journal-owned.
   already_shared = {pid for (_aid, pid) in existing_targets if pid is not None}
   _validate_share_targets(
       session,
       entry,
       audience_ids,
       [pid for pid in person_ids if pid not in already_shared],
   )
   ```
3. Leave the delete / `add_all` / `touch` / commit / logging exactly as they are.
4. Append one sentence to `_validate_share_targets`'s docstring: "`set_visibility` exempts person
   ids that already have a share row on the entry; see the comment there."

Invariants to keep: a person never shared on this entry and lacking a grant still raises
`InvalidShareTargetError` (HTTP 400). A foreign-journal audience still raises. A replayed identical
op is still a no-op (`existing_targets == intended_targets` → no `touch`).

### Step 3 — `EntryOut` fields + `for_reader`; `EntryPageOut.from_page` takes items
**Model:** sonnet — schema addition modeled on `PromptOut.for_reader`.

`backend/src/evertold/api/schemas/entries.py`:
- In the existing `if TYPE_CHECKING:` block, add `from evertold.journals.service import
  ShareTargets` and `from evertold.models import Entry`. Type-only, keeping the layering the block's
  comment describes.
- In `EntryOut`, after `attachments`, add:
  ```python
  # Who a `custom` entry is shared with, for the journal's writer only. `None` means "not
  # disclosed to you", distinct from `[]`, which means "shared with nobody". `EntryOut` also
  # reaches every Viewer through sync pull, and a Viewer must never learn who else can read
  # a memory. So the default is `None`, and only `api/entry_out.py` fills these, via
  # `for_reader`. Any path that calls `model_validate` directly fails closed.
  audience_ids: list[str] | None = None
  person_ids: list[str] | None = None
  ```
- Add a classmethod on `EntryOut`:
  ```python
  @classmethod
  def for_reader(cls, entry: "Entry", *, shares: "ShareTargets | None") -> "EntryOut":
      """Serialise for a caller; `shares` is passed only when the caller writes the journal."""
      out = cls.model_validate(entry)
      if shares is None:
          return out
      return out.model_copy(
          update={"audience_ids": list(shares.audience_ids), "person_ids": list(shares.person_ids)}
      )
  ```
- Change `EntryPageOut.from_page` to `def from_page(cls, page: "EntryPage", items: list[EntryOut])
  -> "EntryPageOut"`, using `items=items` instead of building them. Docstring addition: "`items` are
  serialized by the caller (`api/entry_out.py`), because share targets depend on who is asking."

### Step 4 — `api/entry_out.py` writer-scoped serialization helper
**Model:** sonnet — new 40-line module, fully specified.

New file `backend/src/evertold/api/entry_out.py`:
```python
"""Turn entry rows into `EntryOut` for one caller. The only place share targets are disclosed.

Share targets (`EntryOut.audience_ids` / `person_ids`) are writer-only. Every router that
returns entries calls through here, so the "does this caller write this journal" rule lives once.
"""

from collections.abc import Sequence

from sqlalchemy.orm import Session

from evertold.api.schemas import EntryOut
from evertold.journals.service import share_targets_for
from evertold.journals.visibility import journals_written_by
from evertold.models import Entry


def entries_out(
    session: Session, entries: Sequence[Entry], *, own: frozenset[str]
) -> list[EntryOut]:
    """Serialise `entries`, attaching share targets only to those in a journal in `own`.

    `own` is `journals_written_by(session, caller_id)`; sync already computes it. One share
    query covers the whole batch, and none runs when the caller writes none of these journals.
    """
    written = [entry.id for entry in entries if entry.journal_id in own]
    targets = share_targets_for(session, written)
    return [EntryOut.for_reader(entry, shares=targets.get(entry.id)) for entry in entries]


def entry_out(session: Session, person_id: str, entry: Entry) -> EntryOut:
    """`entries_out` for a single entry, looking up the caller's written journals itself."""
    return entries_out(session, [entry], own=journals_written_by(session, person_id))[0]
```
`targets.get(entry.id)` is `None` for entries outside `own`, which is what keeps Viewers at
`None`. If `from evertold.api.schemas import EntryOut` creates an import cycle, import from
`evertold.api.schemas.entries` instead.

### Step 5 — Route every entry serialization through the helper
**Model:** sonnet — mechanical, with a grep check and leak tests as backstop.

`backend/src/evertold/api/entries.py`: import `from evertold.api.entry_out import entries_out,
entry_out` and `from evertold.journals.visibility import journals_written_by`.
- `create_entry`, `get_entry`, `update_entry`, `publish_entry`, `set_visibility`, `trash_entry`,
  `restore_entry`: replace `EntryOut.model_validate(x)` with `entry_out(db, current.person.id, x)`.
- `list_entries`: `return EntryPageOut.from_page(page, entries_out(db, page.items,
  own=journals_written_by(db, current.person.id)))`.
- Keep `EntryOut` in the import line only while it is still used as a return annotation (it is).

`backend/src/evertold/api/sync.py`: import `from evertold.api.entry_out import entries_out`.
- `pull`: `own` is already computed after `sync_service.pull(...)`. Replace
  `entries=[EntryOut.model_validate(entry) for entry in page.entries]` with
  `entries=entries_out(db, page.entries, own=own)`.
- `push`: before building `SyncPushOut`, serialize every outcome entry in one batch:
  ```python
  pushed = [
      row
      for outcome in outcomes
      for row in (outcome.entry, outcome.conflict_entry)
      if row is not None
  ]
  entry_payloads = {
      out.id: out for out in entries_out(db, pushed, own=own)
  }
  ```
  Then use `entry=None if outcome.entry is None else entry_payloads[outcome.entry.id]`, and the same
  for `conflict_entry`. (The same row appearing in two outcomes serializes identically. Both
  reflect the row's final state, as today.)
- Remove `EntryOut` from sync.py's `evertold.api.schemas` import if it is now unused (ruff F401
  will say).

Done check: `grep -rn "EntryOut.model_validate" backend/src` returns only
`api/schemas/entries.py` (inside `for_reader`).

### Step 6 — Tests
**Model:** sonnet — follows `backend/tests/test_entries_api.py` fixtures and factories.

New file `backend/tests/test_entry_share_targets.py`, implementing the Tests table below. Copy
the `Fixture` dataclass + `owned` fixture pattern and the `_create` helper from
`backend/tests/test_entries_api.py` (lines 23-41). The pure `share_targets_for` cases use the
`db_session` fixture with no `client` (CLAUDE.md test layering). Each endpoint branch gets one
representative test.

### Step 7 — Architecture doc
**Model:** sonnet — short doc edit.

`docs/ARCHITECTURE.md`, section `### Visibility resolution` (line ~122). After the first paragraph,
add one paragraph: "**Share targets are writer-only.** `EntryOut.audience_ids` / `person_ids` carry
an entry's `entry_share` rows only when the caller writes the entry's journal
(`api/entry_out.py`). Every other reader, including every Viewer on sync pull, gets `null`. A
share row naming a person whose grant was revoked is inert (this predicate requires a live grant).
`set_visibility` keeps such a row on re-save rather than rejecting it, so a re-grant restores the
writer's original choice."

## Tests
File: `backend/tests/test_entry_share_targets.py` (factories from `backend/tests/factories.py`;
fixtures `client`, `app_db`, `db_session` from `backend/tests/conftest.py`).

| Test name | Setup | Expected |
|---|---|---|
| `test_share_targets_for_empty_ids_returns_empty_dict` | `db_session`; `share_targets_for(db_session, [])` | `{}` and no query needed |
| `test_share_targets_for_entry_without_rows_maps_to_empty` | `db_session`; `make_entry` standing | `{id: ShareTargets((), ())}` |
| `test_share_targets_for_splits_and_sorts` | `db_session`; entry with 2 person + 2 audience `EntryShare` rows inserted in reverse-id order | tuples sorted ascending, split by kind |
| `test_writer_get_custom_entry_sees_targets` | `owned`; grant `direct`, audience `close`; create, publish, PUT custom `{audience_ids:[close], person_ids:[direct]}`; GET entry | `audience_ids == [close.id]`, `person_ids == [direct.id]` |
| `test_set_visibility_response_reflects_new_targets_not_stale` | as above, then PUT custom with only `other` (granted) | PUT response `person_ids == [other.id]`, `audience_ids == []` (guards the `expire_on_commit=False` stale-cache trap) |
| `test_standing_entry_writer_sees_empty_lists` | `owned`; create + publish | `audience_ids == []`, `person_ids == []` (not `null`) |
| `test_viewer_get_shared_entry_gets_null_targets` | custom entry shared with `direct`; `login_as(direct)`; GET | 200, `audience_ids is None`, `person_ids is None` |
| `test_list_entries_writer_lists_viewer_null` | one custom entry; GET `/api/journals/{id}/entries` as writer then as `direct` | writer item has lists; viewer item has `null` |
| `test_sync_pull_writer_sees_targets_viewer_null` | custom entry shared with `direct`; `POST /api/sync/pull` `{cursor:0}` as writer then as `direct` | writer's entry has lists; viewer's entry has both `null` |
| `test_sync_push_set_visibility_result_carries_targets` | writer pushes a `set_visibility` op (payload shape from `backend/tests/test_sync_api.py`) naming `direct` | `results[0].entry.person_ids == [direct.id]` |
| `test_narrowed_answer_create_reports_asker` | `make_prompt(app_db, journal, author_person_id=asker.id)` (default `visibility=PromptVisibility.private`), asker granted; mirror the setup in `backend/tests/test_answer_audience.py`; POST create with `answered_prompt_id` | response `visibility == "custom"`, `person_ids == [asker.id]` |
| `test_resave_keeps_share_for_revoked_person` | share with `direct` + `kept`; `revoke_viewer(app_db, journal_id=..., person_id=direct.id)`; PUT custom `{person_ids:[direct, kept, newcomer]}` (newcomer granted) | 200; `EntryShare` rows for all three; `direct` still gets 404 on GET (inert) |
| `test_new_ungranted_person_still_rejected` | PUT custom naming a person never shared and holding no grant | 400; share rows unchanged |

## Verification
- `just check-fast` (lint at 0 warnings + backend and frontend unit tests).
- Smoke (intent): with the dev server running and a seeded demo, call `GET /api/entries/{id}` for a
  `custom` entry as its Journaler. Expect `audience_ids` / `person_ids` arrays. As a Viewer it is
  shared with, expect both `null`. In `POST /api/sync/pull` as a Viewer, every entry carries `null`
  for both.
