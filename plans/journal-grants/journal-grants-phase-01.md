# Plan: Journal Grants — Phase 1: Grant/revoke API

## Phase Context

Phase 1 of 2. Today `people_service.grant_viewer` exists, is idempotent, and is called only
from `create_viewer` and the claim path — there is no route that reaches it for a person who
already exists, and no way to take a grant back at all. This phase adds the three admin routes
and the two service functions behind them, with nothing on screen yet.

Run this first. Strategy index: `plans/journal-grants/strategy-journal-grants.md`.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Idempotent grant + audience top-up | `backend/src/evertold/people/service.py:157` (`grant_viewer`) |
| Foreign-audience guard | `backend/src/evertold/people/service.py:182` (`_require_audiences_of`) |
| Journal / person / audience lookups that raise `PersonNotFoundError` | `backend/src/evertold/people/service.py:81-99` |
| Domain exception → HTTP mapping | `backend/src/evertold/main.py:49` (`_ERROR_MAP`) |
| Steward-only router (dependency declared on the router, not per route) | `backend/src/evertold/api/admin.py:73` |
| Audience response shape + ownership re-assert | `backend/src/evertold/api/admin.py:108` (`_audience_out`) |
| Models | `from evertold.models import Audience, AudienceMember, Grant, GrantRole, Journal, Person` |
| Test fixtures | `backend/tests/conftest.py` (`db_session`, `client`, `app_db`) |
| Factories | `backend/tests/factories.py` (`make_person`, `make_steward`, `make_journal`, `make_audience`, `make_grant`, `make_entry`) |
| Closest existing admin-route test module | `backend/tests/test_admin_api.py` |

## Approach

The domain work is already written, so this phase is mostly *exposure* plus one genuinely new
operation, `revoke_viewer`. Revoke deletes the `Grant` row and the person's `AudienceMember`
rows for that journal's audiences, and deliberately leaves `EntryShare` rows in place:
`visible_entry_filter`'s viewer branch is gated on `has_grant`, so the grant alone is the
switch, while `EntryShare` rows record the *Journaler's* per-entry decisions and are inert
without a grant. Deleting them would silently discard an elder's explicit sharing choice, and
re-granting later would not restore it.

`grant_viewer` gains one new guard — refusing a grant naming the journal's own writer. Such a
row is meaningless for reads (the `is_journaler` branch already covers them) but *not*
harmless: `journals/service.py::list_journal_readers` selects on `Grant.role == GrantRole.viewer`,
so a self-grant would offer the Journaler themself as a share target in their own visibility
picker. The guard goes in the service rather than the route because the claim path calls the
same function.

Listing returns a `PersonGrantOut` per grant, resolved to the journal's title and journaler
name so the Steward's screen renders without a second request — the same reasoning
`JournalOut.journaler_display_name` already records. `AdminPersonOut` is deliberately not
touched; `plans/multi-role-people/` phase 1 reshapes it once, properly.

Considered and rejected: a `PATCH /admin/people/{id}` taking a full journal-id list
(replace-all semantics turn a mis-click into a silent revoke of every other journal); soft-
deleting grants with a `revoked_at` column (a migration and a new nullable state on every read
path, for an access label that carries no memory).

## Implementation Steps

### Step 1 — Service: self-grant guard, listing, and revoke

**Model:** opus — `revoke_viewer` decides what survives a revoke, and getting the
`EntryShare` half wrong either leaks entries after a revoke or destroys an elder's sharing
choices; `_require_grants_on`'s coupling to `AudienceMember` is easy to miss.

Modify `backend/src/evertold/people/service.py`.

Add the exception beside `LastStewardError`:

```python
class SelfGrantError(Exception):
    """Refusing to grant somebody read access to the journal they write."""
```

In `grant_viewer`, immediately after the `_require_audiences_of` call, add:

```python
    journal = get_journal(session, journal_id)
    if journal.journaler_person_id == person_id:
        # Not merely redundant — `visible_entry_filter`'s `is_journaler` branch already
        # covers the writer. It is actively wrong: `journals/service.py::list_journal_readers`
        # selects grants with `role == viewer`, so a self-grant would offer the Journaler
        # themself as a share target in their own visibility picker.
        logger.warning("Rejected a viewer grant naming journal %s's own writer", journal_id)
        raise SelfGrantError("They already write this journal.")
```

Add these two functions after `grant_viewer`:

```python
def list_grants(session: Session, person_id: str) -> Sequence[Grant]:
    """Every journal this person has been granted read access to, oldest journal first.

    Ordered by the *journal's* `created_at` rather than by grant, so the Steward's list and
    the Viewer's own header switcher (`journals/service.py::list_journals`, ordered the same
    way) name the journals in the same order. A person reading two journals should not have
    to re-find the switcher's second entry in a different place on the admin screen.
    """
    get_person(session, person_id)
    return (
        session.execute(
            sa.select(Grant)
            .join(Journal, Journal.id == Grant.journal_id)
            .where(Grant.person_id == person_id)
            .order_by(Journal.created_at.asc())
        )
        .scalars()
        .all()
    )


def revoke_viewer(session: Session, *, journal_id: str, person_id: str) -> None:
    """Take a grant back. Idempotent — revoking what is not granted is a no-op, not an error.

    An accepted exception to the no-hard-deletes invariant, on the same grounds as
    `delete_audience`: a grant is an access label, not a memory.

    Two rows go and one stays, deliberately:

    * The `Grant` goes. It is the switch — `journals/visibility.py::visible_entry_filter`
      gates its whole viewer branch on `has_grant`, so this alone ends every read, on every
      path (list, get, search, sync, export), with nothing else to remember.
    * The person's `AudienceMember` rows **for this journal's audiences** go with it. Not for
      visibility (the grant already did that) but for honesty: `set_audience_members` refuses
      an ungranted person (`_require_grants_on`), so a lingering membership would put somebody
      in a roster the Steward cannot then edit.
    * `EntryShare` rows naming this person **stay**. Those are the *Journaler's* explicit
      per-entry decisions about who may read one story. They are inert without a grant, and
      deleting them would silently discard a choice an elder made — and one that a later
      re-grant is expected to restore.
    """
    get_journal(session, journal_id)
    get_person(session, person_id)

    grant = session.get(Grant, {"journal_id": journal_id, "person_id": person_id})
    if grant is None:
        return

    audience_ids = sa.select(Audience.id).where(Audience.journal_id == journal_id)
    session.execute(
        sa.delete(AudienceMember).where(
            AudienceMember.person_id == person_id,
            AudienceMember.audience_id.in_(audience_ids),
        )
    )
    session.delete(grant)
    session.commit()
    logger.info("Revoked person %s's grant on journal %s", person_id, journal_id)
```

`Audience` and `AudienceMember` are already imported at the top of this module; no import
changes are needed.

### Step 2 — Schemas

**Model:** sonnet — additive Pydantic models with every field named here.

Modify `backend/src/evertold/api/schemas.py`. Insert directly after `AdminPersonOut`
(currently line 155):

```python
class PersonGrantOut(BaseModel):
    """One journal an existing person has been granted read access to.

    Carries the journal's title and its writer's name so the Steward's screen renders the row
    without a second request — the same reason `JournalOut` exposes `journaler_display_name`.
    """

    journal_id: str
    journal_title: str
    journaler_display_name: str
    journaler_person_id: str


class GrantCreateIn(BaseModel):
    """Give an existing person read access to one more journal.

    `audience_ids` is optional and defaults to empty, which the route fills with the journal's
    standing audience — the same default `routes/admin/+page.svelte::addViewer` already
    applies when creating a Viewer, so a freshly granted reader can see something immediately.
    """

    journal_id: str
    audience_ids: list[str] | None = None
```

### Step 3 — Error mapping

**Model:** haiku — two mechanical edits in a list `test_admin_grants.py` asserts against.

Modify `backend/src/evertold/main.py`:

1. Add `SelfGrantError` to the `from evertold.people.service import (...)` block at line 32,
   keeping the names alphabetical (`DefaultAudienceInUseError, InvalidAudienceError,
   LastStewardError, PersonNotFoundError, SelfGrantError`).
2. Add to `_ERROR_MAP`, directly after the `LastStewardError` entry:

```python
    (SelfGrantError, 409, "They already write this journal."),
```

### Step 4 — Admin routes

**Model:** sonnet — three routes on a router whose Steward guard is already declared at the
router level; every branch is specified below.

Modify `backend/src/evertold/api/admin.py`.

Add `PersonGrantOut` and `GrantCreateIn` to the `from evertold.api.schemas import (...)` block
(alphabetical: `GrantCreateIn` after `FanoutComposeOut`, `PersonGrantOut` after
`NewViewerIn`).

Add a helper directly below `_admin_person_out` (after line 143):

```python
def _person_grants(db: Session, person_id: str) -> list[PersonGrantOut]:
    grants = service.list_grants(db, person_id)
    journals = {
        journal.id: journal
        for journal in db.query(Journal).filter(
            Journal.id.in_([grant.journal_id for grant in grants])
        )
    }
    return [
        PersonGrantOut(
            journal_id=journal.id,
            journal_title=journal.title,
            journaler_display_name=journal.journaler_display_name,
            journaler_person_id=journal.journaler_person_id,
        )
        for grant in grants
        # A dangling grant is unreachable under the FK, but a 500 on the Steward's people
        # screen is a worse failure than one missing row.
        if (journal := journals.get(grant.journal_id)) is not None
    ]
```

Add the three routes in the `# --- people ---` section, directly after `create_viewer`
(after line 219):

```python
@router.get("/people/{person_id}/grants")
def list_person_grants(person_id: str, db: DbDep) -> list[PersonGrantOut]:
    """Which journals this person can read.

    Deliberately a route of its own rather than a field on `AdminPersonOut`: that schema's
    `role` is a single `Literal` and its `journal_id` is a single id, both of which are wrong
    for a person with more than one relationship. Reshaping them is `plans/multi-role-people/`
    phase 1's job, and doing it twice would be worse than doing it once.
    """
    return _person_grants(db, person_id)


@router.post("/people/{person_id}/grants", status_code=status.HTTP_201_CREATED)
def grant_person_journal(
    person_id: str, payload: GrantCreateIn, current: StewardDep, db: DbDep
) -> list[PersonGrantOut]:
    """Give somebody who already exists read access to one more journal.

    The whole point of the route: `POST /people/viewer` always creates a *new* Person, so a
    granddaughter reading both grandparents' journals needed two accounts, two links and two
    devices' worth of history.

    With no `audience_ids`, they join the journal's standing audience — the same default
    `routes/admin/+page.svelte::addViewer` applies, and without it a new grant would see
    nothing at all until somebody edited a group.

    201 and idempotent: `grant_viewer` tops up rather than duplicating, so a double-tapped
    button is a no-op, not a second grant. Returns the person's full grant list so the caller
    never has to follow up with a GET.
    """
    person = service.get_person(db, person_id)
    journal = service.get_journal(db, payload.journal_id)

    audience_ids = payload.audience_ids
    if audience_ids is None:
        audiences = service.list_audiences(db, journal.id)
        default = next(
            (a for a in audiences if a.id == journal.default_audience_id),
            audiences[0] if audiences else None,
        )
        audience_ids = [default.id] if default is not None else []

    service.grant_viewer(
        db, journal_id=journal.id, person_id=person.id, audience_ids=audience_ids
    )
    db.commit()
    logger.info(
        "Steward %s granted person %s access to journal %s",
        current.person.id,
        person_id,
        journal.id,
    )
    return _person_grants(db, person_id)


@router.delete("/people/{person_id}/grants/{journal_id}")
def revoke_person_journal(
    person_id: str, journal_id: str, current: StewardDep, db: DbDep
) -> list[PersonGrantOut]:
    """Take a grant back. Idempotent, and never touches a word anybody wrote.

    200 with the remaining grants rather than 204: the Steward's screen re-renders from this
    response, and a revoke that races another tab should leave both showing the truth.
    """
    service.revoke_viewer(db, journal_id=journal_id, person_id=person_id)
    logger.info(
        "Steward %s revoked person %s's access to journal %s",
        current.person.id,
        person_id,
        journal_id,
    )
    return _person_grants(db, person_id)
```

Note the explicit `db.commit()` in the POST: `grant_viewer` only `flush()`es (its callers own
the transaction — see `create_viewer`, which commits after calling it), so without this the
grant is never persisted.

### Step 5 — Backend tests

**Model:** haiku — every case, its setup and its expectation are in the table below; the
module is a straight transcription against existing factories.

Create `backend/tests/test_admin_grants.py`, modelled on `backend/tests/test_admin_api.py`
(same `client` / `app_db` fixtures and the same steward-session helper that module uses).

## Tests

Fixtures: `backend/tests/conftest.py` (`db_session`, `client`, `app_db`);
factories from `backend/tests/factories.py`.

| Test name | Setup | Expected result |
|---|---|---|
| `test_grant_adds_journal_and_standing_audience` | Journaler A + journal A (standing audience "Family"); existing Viewer V granted on journal B | `POST /api/admin/people/{V}/grants {"journal_id": A}` → 201; body lists both journals; `Grant` row exists; V is an `AudienceMember` of A's default audience |
| `test_grant_is_idempotent` | As above, called twice | Second call → 201, body still has exactly 2 entries, exactly one `Grant` row, one `AudienceMember` row |
| `test_grant_with_explicit_audiences` | Journal A with audiences "Family" (default) and "Close" | `POST` with `audience_ids: [close.id]` → V is a member of "Close" only, not of "Family" |
| `test_grant_rejects_foreign_audience` | Journals A and B; audience belongs to B | `POST` for journal A with B's audience id → 400, detail "That group doesn't belong to this journal.", no `Grant` row written |
| `test_grant_rejects_self` | Journaler A | `POST /api/admin/people/{A}/grants {"journal_id": A_journal}` → 409, detail "They already write this journal." |
| `test_grant_unknown_person_or_journal` | — | Both → 404 with "We couldn't find that person." / "We couldn't find that journal." |
| `test_grant_on_journal_with_no_audiences` | Journal with `default_audience_id = None` and no audiences | 201, grant exists, no `AudienceMember` row, no crash |
| `test_revoke_removes_grant_and_membership` | V granted on A, member of A's "Family" | `DELETE /api/admin/people/{V}/grants/{A}` → 200, body excludes A; no `Grant`, no `AudienceMember` for A's audiences |
| `test_revoke_keeps_membership_of_other_journals` | V granted on A and B, member of an audience in each | Revoking A leaves B's `Grant` and B's `AudienceMember` intact |
| `test_revoke_keeps_entry_shares` | Journaler A shared one `custom` entry directly with V (`EntryShare.person_id = V`); V granted on A | After revoke: the `EntryShare` row still exists, and `visible_entry_filter(V)` no longer matches that entry |
| `test_revoke_is_idempotent` | V holds no grant on A | `DELETE` → 200, empty-or-unchanged list, no error |
| `test_revoke_ends_reads` | V granted on A, one published `standing` entry, V in the default audience | Before: `GET /api/journals` as V lists A. After revoke: it does not, and `GET /api/entries/{id}` as V → 404 |
| `test_grants_require_steward` | Signed in as the Journaler, not the Steward | `GET`, `POST` and `DELETE` all → 403 |
| `test_grant_list_orders_by_journal_created_at` | V granted on B (created first) then A | `GET` returns B before A, matching `list_journals` |

## Verification

```powershell
cd backend; uv run pytest tests/test_admin_grants.py -x -q
cd backend; uv run pytest tests/test_admin_api.py tests/test_visibility.py tests/test_claim_api.py -q
cd backend; uv run ruff check src tests
```

`test_claim_api.py` is in the list because `grant_viewer`'s new self-grant guard sits on the
claim path's idempotent top-up (`api/auth.py::claim`); that suite is what proves the guard
does not reject a legitimate invite redemption.
