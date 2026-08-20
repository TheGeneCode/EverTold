# Plan: Remove mistakenly-added people — Phase 1: Schema + removal core

## Phase Context

Phase 1 of 4. Nothing exists yet — `person` has no removal state at all
(`importer/people.py::match_people` still says so in its docstring: "there is no soft-delete
on `person`").
This phase adds the two columns, the service functions that remove and restore a person, and
the two chokepoints — session auth and outbound mail — that make removal actually end access.
Run this before `remove-people-phase-02.md`.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

Strategy index (decisions, naming rationale, out-of-scope list):
`c:/Users/localuser/dev/evertold/plans/remove-people/strategy-remove-people.md`.

## Context

`docs/FUTURE-IDEAS.md` item 9: a Steward can add people but never take one back, so a wrong
name or a duplicate row is permanent. Removal must end every read and every email without
destroying anything — and when the removed person writes a journal, the journal is retired
(cadence off, dropped from Viewers' listings) rather than deleted.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| `Person` model | `c:/Users/localuser/dev/evertold/backend/src/evertold/models/people.py` (`class Person`, line 14) |
| `Journal` model | `c:/Users/localuser/dev/evertold/backend/src/evertold/models/journal.py` (`class Journal`) |
| Nullable-person-column migration precedent | `c:/Users/localuser/dev/evertold/backend/alembic/versions/b0994cfd1a72_add_person_default_surface.py` |
| Current alembic head | `f1d74718b35f` (`f1d74718b35f_add_reaction.py`) — the new migration's `down_revision` |
| People service | `c:/Users/localuser/dev/evertold/backend/src/evertold/people/service.py` |
| Pre-declared, already-mapped exception | `people/service.py::LastStewardError` (mapped in `main.py::_ERROR_MAP` to 409, "There has to be at least one helper.") — no raiser yet |
| Idempotent session revocation | `from evertold.auth.sessions import revoke_session` |
| Burn outstanding links | `from evertold.auth.links import _invalidate_unused` |
| Auth chokepoint | `c:/Users/localuser/dev/evertold/backend/src/evertold/auth/deps.py::resolve_current_person` |
| Mail gate | `c:/Users/localuser/dev/evertold/backend/src/evertold/mail/prefs.py::may_send` |
| Password login query | `c:/Users/localuser/dev/evertold/backend/src/evertold/api/auth.py::login` (line ~145) |
| Claim redemption | `c:/Users/localuser/dev/evertold/backend/src/evertold/api/auth.py::claim` (line ~247) |
| Test factories | `c:/Users/localuser/dev/evertold/backend/tests/factories.py` — `make_person`, `make_steward`, `make_journal`, `make_grant`, `make_entry`, `make_audience`, `make_link`, `steward_client`, `login_as` |
| Test fixtures | `c:/Users/localuser/dev/evertold/backend/tests/conftest.py` — `db_session`, `client`, `app_db` |
| Model↔migration drift guard | `c:/Users/localuser/dev/evertold/backend/tests/test_migrations.py::test_migration_matches_metadata` (compares column sets AND index names) |

## Approach

Two nullable timestamps, no server default: `person.removed_at` and `journal.retired_at`. NULL
is today's behaviour for every existing row, so the migration changes nothing until a Steward
acts. `remove_person` stamps `removed_at`, revokes every device session, burns every unused
claim/invite link, and — only if that person writes a journal — stamps `journal.retired_at` and
forces `cadence = off`. It deletes **nothing**: `Grant`, `AudienceMember` and `EntryShare` rows
all survive, which is what makes `restore_person` a true undo (the same reasoning `revoke_viewer`
already documents for `EntryShare`).

Enforcement lives at one chokepoint per direction rather than being sprinkled across read
paths: `resolve_current_person` refuses a removed person so no route can mint or accept a
session for them, and `may_send` refuses them so no mail kind can reach them. The two paths
that create a session without going through `resolve_current_person` — password `login` and
link `claim` — get their own explicit refusals. Rejected: deleting the grants instead, which
would have needed no new checks but would make Restore lossy and leave a removed Steward
holding a live session.

## Implementation Steps

**Model profile:** 2 opus · 4 sonnet · 0 haiku — assumes `/implement-plan` runs on Sonnet;
`opus` steps escalate to a subagent.

### Step 1 — Add the two columns to the models

**Model:** sonnet — two field additions modelled on an existing column in the same files.

In `c:/Users/localuser/dev/evertold/backend/src/evertold/models/people.py`, in `class Person`,
immediately **after** the `default_surface` column and **before** `created_at`, add:

```python
    # Removed from the family by a Steward (FUTURE-IDEAS item 9). Deliberately NOT named
    # `deleted_at`: every other `deleted_at` in this schema means "in the 30-day trash, and
    # `jobs/purge.py` may hard-delete it". A removed person is never purged and `Person` is
    # not a `SyncMixin`, so the different name is the guard against a future purge job
    # treating a person like a trashed entry.
    #
    # Removal deletes nothing. `Grant`, `AudienceMember` and `EntryShare` rows all survive,
    # inert, exactly as `people/service.py::revoke_viewer` already preserves shares — which is
    # what lets `restore_person` give back the same journals and the same groups. Enforcement
    # is one chokepoint: `auth/deps.py::resolve_current_person` refuses a removed person, so
    # no route can hold a session for them.
    removed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
```

In `c:/Users/localuser/dev/evertold/backend/src/evertold/models/journal.py`, in `class Journal`,
immediately **after** the `timezone` column and **before** `created_at`, add:

```python
    # Retired because the person who writes it was removed (`people/service.py::remove_person`).
    # A listing state, never an access gate: `GET /api/journals` drops a retired journal, which
    # prunes it from the client mirror (`sync/mirror.ts::putJournals` replaces rather than
    # merges) and so out of the feed — but `journals/visibility.py::visible_entry_filter` is
    # untouched, because that predicate is the one place entry visibility is decided and it is
    # pinned by `tests/test_visibility_property.py`. Entries, shares and export are unaffected:
    # a family must always be able to walk away with the whole archive.
    retired_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
```

No import changes are needed — both files already import `UTCDateTime` and `datetime`.

### Step 2 — The migration

**Model:** sonnet — mechanical, but `test_migration_matches_metadata` compares the result to
model metadata, so the column names and types must match Step 1 exactly.

Create
`c:/Users/localuser/dev/evertold/backend/alembic/versions/e5b1c93a72d4_add_person_removed_at_journal_retired_at.py`:

```python
"""add person removed_at and journal retired_at

Two nullable timestamps, no server default. NULL — the value every existing row gets — means
"live" and "not retired", which is exactly today's behaviour, so this migration changes nothing
for anybody until a Steward removes someone.

Deliberately not called `deleted_at`. Every other `deleted_at` in this schema is trash that
`jobs/purge.py` may hard-delete; neither of these ever is. See `models/people.py::Person` for
the full reasoning.

Reversible: both are plain nullable columns, so `downgrade` drops them and loses only the
removal state itself.

Revision ID: e5b1c93a72d4
Revises: f1d74718b35f
Create Date: 2026-08-19 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "e5b1c93a72d4"
down_revision: str | Sequence[str] | None = "f1d74718b35f"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("person", sa.Column("removed_at", sa.DateTime(), nullable=True))
    op.add_column("journal", sa.Column("retired_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    op.drop_column("journal", "retired_at")
    op.drop_column("person", "removed_at")
```

`sa.DateTime()` is correct here even though the models use `UTCDateTime`: that class is a
`TypeDecorator` whose `impl` is `sa.DateTime` (`models/base.py:56`), SQLite reflects both as
`DATETIME`, and `a1c7e4b90d31_add_email_queue_state.py:39` already adds a `UTCDateTime` model
column this way with `test_migration_matches_metadata` green. Do not write
`evertold.models.base.UTCDateTime()` — only the v1 baseline does that, and only because it was
autogenerated.

### Step 3 — `remove_person`, `restore_person`, `removal_impact`

**Model:** opus — this step decides what a removal destroys, and the answer is "nothing". A
mistake here silently discards a Steward's grants or an elder's per-entry share decisions, and
no test outside this plan would catch it.

Everything below goes in `c:/Users/localuser/dev/evertold/backend/src/evertold/people/service.py`.
That file already imports: `logging`, `Sequence` from `collections.abc`, `dataclass` from
`dataclasses`, `Literal` from `typing`, `sqlalchemy as sa`, `Session` from
`sqlalchemy.orm`, `hash_password` from `evertold.auth.passwords`, and from `evertold.models`:
`Audience, AudienceMember, DeviceSession, EntryShare, Grant, GrantRole, Journal, Person`.

**3a — new imports.** Add at the top, keeping alphabetical order within each group (do not
hand-fix ordering; `ruff format` owns it):

```python
from evertold.auth.links import _invalidate_unused
from evertold.auth.sessions import revoke_session
from evertold.models import Cadence, Entry, LinkPurpose
from evertold.models.base import utcnow
```

`evertold.auth.sessions` imports only `auth.tokens`, `config` and `models`, and
`evertold.auth.links` does not import `people.service`, so neither creates a cycle.

**3b — new exception**, placed immediately after `class AlreadyWritesError`:

```python
class SelfRemovalError(Exception):
    """Refusing to remove the Steward making the request — it would sign them out mid-action."""
```

**3c — the impact dataclass**, placed immediately after `class PersonJournal`:

```python
@dataclass(frozen=True)
class RemovalImpact:
    """What removing this person would actually do, for the Steward to read before they tap.

    Computed, never stored. `blocked` is the reason removal would be refused, or None — the
    admin screen reads it to disable the control *and* explain why, rather than offering a
    button whose only outcome is a 409.
    """

    person_id: str
    display_name: str
    #: The journal they write, which removal would retire. None for somebody who only reads.
    writes_journal_id: str | None
    writes_journal_title: str | None
    #: Memories in that journal that are not in the trash. The number the warning quotes.
    entry_count: int
    #: How many *other* people would lose sight of that journal when it retires.
    reader_count: int
    #: How many journals this person would stop being able to read.
    reads_count: int
    #: Live device sessions that would be signed out.
    device_count: int
    blocked: Literal["last_steward", "self"] | None
```

**3d — `removal_impact`**, placed after `person_roles`:

```python
def removal_impact(session: Session, *, person_id: str, actor_person_id: str) -> RemovalImpact:
    """Everything the Steward's warning needs, in one call. Read-only — commits nothing.

    `actor_person_id` is the Steward making the request, so `blocked` can name self-removal
    before the button is ever offered. Kept a separate read rather than folded into
    `AdminPersonOut`: the people *list* renders one row per person and must not run four extra
    counting queries per row for a control only the person's own page shows.
    """
    person = get_person(session, person_id)
    journals = person_journals(session, person_id)
    written = next((entry for entry in journals if entry.relation == "writes"), None)

    entry_count = 0
    reader_count = 0
    if written is not None:
        entry_count = session.execute(
            sa.select(sa.func.count(Entry.id)).where(
                Entry.journal_id == written.journal.id, Entry.deleted_at.is_(None)
            )
        ).scalar_one()
        reader_count = session.execute(
            sa.select(sa.func.count(Grant.person_id)).where(
                Grant.journal_id == written.journal.id, Grant.role == GrantRole.viewer
            )
        ).scalar_one()

    return RemovalImpact(
        person_id=person.id,
        display_name=person.display_name,
        writes_journal_id=written.journal.id if written else None,
        writes_journal_title=written.journal.title if written else None,
        entry_count=entry_count,
        reader_count=reader_count,
        reads_count=sum(1 for entry in journals if entry.relation == "reads"),
        device_count=sum(
            1 for device in list_devices(session, person_id) if device.revoked_at is None
        ),
        blocked=_removal_block(session, person=person, actor_person_id=actor_person_id),
    )


def _removal_block(
    session: Session, *, person: Person, actor_person_id: str
) -> Literal["last_steward", "self"] | None:
    """Why removal would be refused, or None. The single source both `removal_impact` and
    `remove_person` read, so the screen's explanation and the route's 409 can never disagree."""
    if person.id == actor_person_id:
        return "self"
    if person.is_steward and _live_steward_count(session, excluding_person_id=person.id) == 0:
        return "last_steward"
    return None


def _live_steward_count(session: Session, *, excluding_person_id: str) -> int:
    """Stewards who are not removed, ignoring one person.

    `removed_at`, not just `is_steward`: a removed Steward keeps `is_steward` True so
    `restore_person` is a true undo, which means counting rows alone would happily leave a
    family with a Steward who cannot sign in — locked out permanently, which is the exact
    thing `LastStewardError` exists to prevent.
    """
    return session.execute(
        sa.select(sa.func.count(Person.id)).where(
            Person.is_steward.is_(True),
            Person.removed_at.is_(None),
            Person.id != excluding_person_id,
        )
    ).scalar_one()
```

**3e — `remove_person` and `restore_person`**, placed immediately after `revoke_viewer` (they
belong beside it: same "an access label is not a memory" reasoning, one step further):

```python
def remove_person(session: Session, *, person_id: str, actor_person_id: str) -> Person:
    """Remove somebody from the family. Reversible by `restore_person`. Commits.

    **Deletes nothing.** Not one row. `Grant`, `AudienceMember` and `EntryShare` rows all stay
    exactly where they are, for the reason `revoke_viewer` already gives for shares: they are
    somebody's recorded decision, they are inert once nothing can authenticate as this person,
    and throwing them away would make Restore a re-setup rather than an undo. Entries the
    person wrote are untouched — memories are sacred, and that is the whole point of retiring
    the journal instead of deleting it.

    What it does do, in order:

    * Stamps `person.removed_at`. This is the switch. `auth/deps.py::resolve_current_person`
      refuses a removed person, so every authenticated route stops for them at once, and
      `mail/prefs.py::may_send` refuses them, so every kind of email stops too.
    * Revokes every live `DeviceSession`. Belt-and-braces on top of the auth check — a
      lingering live row would be a lie in the Steward's device list.
    * Burns every unused claim and invite link, so a link already texted to the wrong person
      cannot mint a session that `resolve_current_person` would then have to catch.
    * If they write a journal: stamps `journal.retired_at` and forces `cadence = Cadence.off`.
      Retirement drops the journal out of `journals/service.py::list_journals`, which prunes it
      from every Viewer's mirror and feed; cadence-off stops the scheduler queueing questions
      at a journal nobody can answer. `visible_entry_filter` is deliberately NOT consulted or
      changed — see `models/journal.py::Journal.retired_at`.

    Idempotent: removing an already-removed person leaves `removed_at` where it is (a second
    stamp would misreport when access actually ended) and re-runs the rest harmlessly.

    Refuses two cases, both via `_removal_block` so the screen's warning and this 409 agree:
    the caller themself (`SelfRemovalError`) and the last live Steward (`LastStewardError`).
    """
    person = get_person(session, person_id)
    block = _removal_block(session, person=person, actor_person_id=actor_person_id)
    if block == "self":
        raise SelfRemovalError("You can't remove yourself.")
    if block == "last_steward":
        raise LastStewardError("There has to be at least one helper.")

    if person.removed_at is None:
        person.removed_at = utcnow()

    for device in list_devices(session, person_id):
        # revoke_session commits per call and is idempotent; re-revoking does not move
        # `revoked_at`.
        revoke_session(session, device)

    for purpose in (LinkPurpose.claim, LinkPurpose.invite):
        _invalidate_unused(session, person_id=person_id, purpose=purpose)

    written = session.execute(
        sa.select(Journal).where(Journal.journaler_person_id == person_id)
    ).scalars().first()
    if written is not None:
        if written.retired_at is None:
            written.retired_at = utcnow()
        written.cadence = Cadence.off

    session.commit()
    logger.info(
        "Removed person %s from the family%s",
        person_id,
        f" and retired journal {written.id}" if written is not None else "",
    )
    return person


def restore_person(session: Session, *, person_id: str) -> Person:
    """Put a removed person back. Commits. A no-op on somebody who is not removed.

    A true undo, because removal deleted nothing: clearing `removed_at` restores every grant
    and every group membership exactly as they were, and un-retiring their journal puts it back
    in every Viewer's switcher and feed on the next boot.

    Two things deliberately do NOT come back:

    * **Sessions.** Every device has to claim a fresh link. Restoring a revoked session would
      re-arm a cookie on a phone that may be the reason the person was removed.
    * **Cadence.** The journal comes back with `cadence` still `off`, so a Steward chooses a
      schedule deliberately rather than an elder being surprised by a question on a journal
      that was retired last month.
    """
    person = get_person(session, person_id)
    if person.removed_at is None:
        return person
    person.removed_at = None

    written = session.execute(
        sa.select(Journal).where(Journal.journaler_person_id == person_id)
    ).scalars().first()
    if written is not None:
        written.retired_at = None

    session.commit()
    logger.info("Restored person %s to the family", person_id)
    return person
```

### Step 4 — The two auth chokepoints

**Model:** opus — this is the security boundary of the whole feature. If any one of these three
edits is missed, a removed person keeps a working session or can mint a new one, and every test
in this plan that checks *lists* would still pass.

**4a — `c:/Users/localuser/dev/evertold/backend/src/evertold/auth/deps.py`, in
`resolve_current_person`.** Immediately after the existing `if person is None:` block (the one
logging "Device session %s references a missing person") and **before** the `is_expired` check,
insert:

```python
    if person.removed_at is not None:
        # The chokepoint for `people/service.py::remove_person`. Removal revokes every session
        # too, so this is belt-and-braces — but it is the check that makes removal a *boundary*
        # rather than a list filter: any session that survives a race, a restore of an old
        # database, or a future code path that forgets to revoke, stops here.
        logger.info("Rejected a session for removed person %s", person.id)
        return None
```

Do not distinguish this rejection in the response: `get_current_person` raises the same uniform
401 (`_NOT_SIGNED_IN`) for every failure mode, deliberately.

**4b — `c:/Users/localuser/dev/evertold/backend/src/evertold/api/auth.py`, in `login`** (around line
145). A Steward with a password never passes through `resolve_current_person` to sign in, so add
`Person.removed_at.is_(None)` to the existing `select`:

```python
    person = db.execute(
        select(Person).where(
            Person.display_name == payload.display_name,
            Person.is_steward.is_(True),
            # A removed Steward keeps `password_hash` and `is_steward` so `restore_person` is a
            # true undo — which means this query is the only thing stopping them signing back
            # in. Filtered here rather than after the fetch so the unknown-name and
            # removed-person branches stay indistinguishable, and the dummy-hash timing
            # equalisation below still holds.
            Person.removed_at.is_(None),
        )
    ).scalar_one_or_none()
```

Leave the `verify_password` call and its dummy-hash comment exactly as they are — filtering in
the query keeps `person is None` for a removed Steward, which is what preserves the constant
cost.

**4c — `c:/Users/localuser/dev/evertold/backend/src/evertold/api/auth.py`, in `claim`** (around line
274). Immediately after `person = people_service.get_person(db, token.person_id)` and **before**
`journal = _journal_for_claim(db, token, person)`, insert:

```python
    if person.removed_at is not None:
        # `remove_person` burns every unused link, so a live token for a removed person should
        # be unreachable — but `redeem_link` has already stamped `used_at` by the time we get
        # here, and minting a session for somebody the Steward removed is the one outcome this
        # route must never produce. Answered as "unusable", the same kind copy an expired link
        # gets: there is nothing an elder holding the wrong link can act on in the difference.
        logger.warning("Refused a claim for removed person %s", person.id)
        return JSONResponse(
            status_code=400,
            content=ClaimUnusableOut(steward_name=_steward_name(db)).model_dump(),
        )
```

`ClaimUnusableOut` and `_steward_name` are already imported and used in this function's
`LinkUnusableError` branch — reuse them, do not add imports.

### Step 5 — The mail chokepoint

**Model:** sonnet — one clause in one function, with `mail/worker.py`'s existing re-check as
the backstop.

In `c:/Users/localuser/dev/evertold/backend/src/evertold/mail/prefs.py::may_send`, change the
first guard from `if person is None or not person.email:` to:

```python
    if person is None or not person.email:
        return False
    if person.removed_at is not None:
        # Every producer calls this, and `mail/worker.py::build_message` re-checks it at send
        # time as the authoritative gate — so one clause here stops all four kinds, including
        # jobs that were already queued when the Steward removed them. `link` mail has no
        # toggle (`TOGGLE_BY_KIND` has no entry for it) and would otherwise sail through.
        return False
```

Also add one line to the module docstring's bullet list, beside the "A person with no address is
not a special case" bullet:

```
* **A removed person is not a special case either.** `may_send` returns False for them, so a
  queued nudge or digest dies quietly at send time rather than needing every producer to
  remember.
```

### Step 6 — Tests

**Model:** sonnet — the assertions are security assertions and several depend on reading the
real fixture wiring in `conftest.py`/`factories.py`; not mechanical enough for haiku.

Create `c:/Users/localuser/dev/evertold/backend/tests/test_remove_person.py`. Use the `db_session`
fixture for service-level tests and `client` + `steward_client`/`login_as` for the two
route-level ones. Import the service as
`from evertold.people import service as people_service` and the factories from
`tests.factories`. Cover exactly the table in **Tests** below.

## Tests

All in `backend/tests/test_remove_person.py` unless noted. Fixtures: `db_session` (service
tests), `client` (route tests) from `backend/tests/conftest.py`; builders from
`backend/tests/factories.py`.

| Test name | Setup | Expected result |
|---|---|---|
| `test_remove_person_stamps_removed_at` | `make_person` viewer + `make_steward` actor | `person.removed_at` is not None; a second `remove_person` call leaves the same timestamp |
| `test_remove_person_keeps_grants_and_memberships` | journal + `make_grant` viewer + `make_audience` with the viewer as a member + `share_entry` naming them | after removal the `Grant`, `AudienceMember` and `EntryShare` rows all still exist |
| `test_remove_person_revokes_every_session` | two `DeviceSession` rows via `create_device_session` | both have `revoked_at` set after removal |
| `test_remove_person_burns_unused_links` | `make_link` unused claim + unused invite + one already-used link | both unused links have `used_at` stamped; the used one keeps its original `used_at` |
| `test_remove_journaler_retires_journal` | `make_journal` with `cadence = Cadence.weekly` | `journal.retired_at` is not None and `journal.cadence is Cadence.off`; the journal's entries are all still present with `deleted_at is None` |
| `test_remove_viewer_retires_nothing` | viewer with a grant only | no `Journal` row anywhere gains a `retired_at` |
| `test_remove_last_live_steward_refused` | one steward only, another Steward as actor is impossible — use a second steward as actor then remove them so only one is live, then attempt the last | `LastStewardError` |
| `test_remove_last_steward_counts_removed_stewards_as_gone` | two stewards, A removed already; actor is a third live steward; attempt to remove B | `LastStewardError` — a removed Steward does not count as cover |
| `test_remove_self_refused` | steward removing their own `person_id` | `SelfRemovalError` |
| `test_restore_person_is_a_true_undo` | grant + audience membership + retired journal, then `remove_person`, then `restore_person` | `removed_at is None`, `journal.retired_at is None`, the same `Grant` and `AudienceMember` rows are intact, and `journal.cadence is Cadence.off` (cadence deliberately stays off) |
| `test_restore_person_leaves_sessions_revoked` | as above with one device session | the `DeviceSession.revoked_at` is still set after restore |
| `test_restore_person_on_live_person_is_a_noop` | never-removed person | returns the person, `removed_at` still None, no exception |
| `test_removal_impact_counts_entries_readers_and_reads` | journaler with 3 published entries + 1 trashed, 2 viewer grants; the journaler also reads one other journal | `entry_count == 3`, `reader_count == 2`, `reads_count == 1`, `writes_journal_id` is their journal, `blocked is None` |
| `test_removal_impact_blocked_self_and_last_steward` | actor == subject; and a lone steward | `blocked == "self"`; `blocked == "last_steward"` |
| `test_removed_person_session_is_rejected` (route) | claim a link to get a session cookie, then `remove_person`, then `GET /api/me` | 401 |
| `test_removed_steward_cannot_log_in` (route) | bootstrap a steward, add a second live steward, remove the first, `POST /api/auth/login` with their real password | 401 with the standard bad-credentials copy |
| `test_removed_person_cannot_claim_a_link` (route) | issue a claim link, remove the person **without** the link being burned (stamp `removed_at` directly on the row so the link survives), `POST /api/auth/claim` | 400 with the unusable-link shape, and no session cookie is set |
| `test_may_send_refuses_a_removed_person` | person with an email and all toggles True, `removed_at` set | `may_send(person, kind)` is False for `"nudge"`, `"digest"`, `"answered"`, `"asked"` and `"link"` |
| `test_migration_matches_metadata` (existing, `tests/test_migrations.py`) | no change — must keep passing | confirms the migration's columns match Step 1's models |
| `test_downgrade_then_upgrade_round_trips_with_real_rows` (existing) | no change — must keep passing | confirms the new migration is reversible |

## Verification

```
cd c:/Users/localuser/dev/evertold/backend && uv run pytest tests/test_remove_person.py tests/test_migrations.py tests/test_auth.py tests/test_claim_api.py tests/test_mail_prefs.py tests/test_mail_worker.py -x -q
cd c:/Users/localuser/dev/evertold/backend && uv run pytest -x -q -n auto
cd c:/Users/localuser/dev/evertold/backend && uv run ruff check src tests alembic && uv run ruff format --check src tests alembic
```

Manual smoke test — the migration must apply to the live dev database, not just to a fresh one:

```
cd c:/Users/localuser/dev/evertold/backend && uv run alembic upgrade head
cd c:/Users/localuser/dev/evertold/backend && uv run alembic downgrade -1 && uv run alembic upgrade head
```
