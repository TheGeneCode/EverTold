# Plan: One Person, More Than One Role — Phase 1: Honest person shape

## Phase Context

Phase 1 of 4. Today `_person_role` (`backend/src/evertold/api/admin.py:121`) returns
`"steward"` before it looks at anything else, and `_admin_person_out` takes `.limit(1)` on
grants — so a Steward who also writes, and a Journaler who also reads, are each displayed as
one thing. There is also nowhere to record which app such a person should open first.

This phase makes the **backend's** picture of a person honest: a `roles` list, a `journals`
list with a relation on each, a persisted `default_surface`, and a route to set it. No
frontend changes and no behaviour change for anybody who holds exactly one role.

Run this after `plans/journal-grants/journal-grants-phase-01.md`.
Strategy index: `plans/multi-role-people/strategy-multi-role-people.md`.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Additive-migration + reversible `downgrade()` shape; **current alembic head** | `backend/alembic/versions/b8e2f5a71c04_add_person_notify_prefs.py` (revision `b8e2f5a71c04`) |
| Model column style (`Mapped[...]`, `mapped_column`, explicit index names) | `backend/src/evertold/models/people.py:14` |
| Model↔migration drift check (compares index names, not just columns) | `backend/tests/test_migrations.py::test_migration_matches_metadata` |
| "Writes or is granted" query + its `created_at` ordering | `backend/src/evertold/journals/service.py:117` (`list_journals`) |
| The row this replaces | `backend/src/evertold/api/admin.py:121-143` (`_person_role`, `_admin_person_out`) |
| Small single-purpose admin `PATCH` | `backend/src/evertold/api/admin.py:705` (`patch_cadence`) |
| Set-only patch via `model_fields_set` | `backend/src/evertold/api/admin.py:400` (`patch_person_contact`) |
| Domain exception → HTTP mapping | `backend/src/evertold/main.py:49` (`_ERROR_MAP`) |
| Factories / fixtures | `backend/tests/factories.py`, `backend/tests/conftest.py` |

## Approach

Two new derived views of a person, both computed in `people/service.py` so the sync layer and
a future CLI can reuse them, and both stated as *lists* because the singular has been the bug
all along.

`AdminPersonOut` gains `roles`, `journals` and `default_surface` and **keeps** `role` and
`journal_id`, redefined in their docstrings as the *primary* relationship. That is deliberate:
five frontend call sites read the singular fields today (`roleLabel`, `sortPeople`, the
prompts/facts links, the create-viewer picker, `grantableJournals`), and migrating them in the
same commit as a schema change is a flag day. Phase 4 moves them one at a time, with the
plural fields already shipping and already tested.

`default_surface` is a nullable string with no server default: NULL means "work it out", which
is the behaviour every existing person already has, so the migration changes nothing for
anybody. Validation of *whether the person can actually reach* the stored surface is
deliberately not here — it belongs in `landingRouteFor` (phase 2), because a grant revoked
after the Steward set `'feed'` must degrade at read time, not be caught once at write time and
then be wrong forever. The route validates only that the value is one of the three known
surfaces, which Pydantic's `Literal` does for free.

Considered and rejected: an enum column (`enum_type(...)` would need a migration to add a
fourth surface later, and this is a routing hint, not a domain state); storing the landing
*route* (`/home`) rather than a surface name (couples the database to SvelteKit's URLs).

## Implementation Steps

### Step 1 — Migration

**Model:** opus — SQLite migrations are a known silent-failure surface here (no
`ADD COLUMN NOT NULL` without a server default), and `test_migrations.py` compares this
against model metadata including index names.

Create `backend/alembic/versions/<rev>_add_person_default_surface.py`. Generate the revision
id with `uv run alembic revision -m "add person default surface"` so it chains correctly, then
replace the body:

```python
"""add person default surface

Which app a person opens first, when they hold more than one role. NULL — the value every
existing row gets — means "work it out from what they hold", which is exactly today's
behaviour, so this migration changes nothing for anybody until a Steward sets it.

Nullable with no server default on purpose. A non-null default would have to pick a surface
for every person in the table, and picking wrong for an elder is the failure this whole
feature exists to fix. Validation that the stored surface is one the person can still reach
lives in `frontend/src/lib/session.ts::landingRouteFor`, at read time: a grant revoked after
the Steward chose "feed" must degrade gracefully, not strand them.

Revision ID: <rev>
Revises: b8e2f5a71c04
Create Date: <generated>

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "<rev>"
down_revision: str | Sequence[str] | None = "b8e2f5a71c04"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("person", sa.Column("default_surface", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("person", "default_surface")
```

### Step 2 — Model column

**Model:** sonnet — one column, and `test_migrations.py::test_migration_matches_metadata` is
the verifier.

Modify `backend/src/evertold/models/people.py`. Add to `Person`, directly after
`unsubscribe_token` (line 53):

```python
    # Which app this person opens first, when they hold more than one role: "admin",
    # "journal", "feed", or NULL for "work it out from what they hold". A plain String, not
    # an enum: this is a routing hint the family can change, not a domain state anything
    # branches on, and `landingRouteFor` re-validates it against what the person can actually
    # reach on every boot — a stored surface they have since lost access to falls back rather
    # than stranding them.
    default_surface: Mapped[str | None] = mapped_column(String)
```

### Step 3 — Service: roles, journals, and the surface setter

**Model:** sonnet — one query and two pure derivations, all specified below; covered by
`test_admin_people_roles.py`.

Modify `backend/src/evertold/people/service.py`.

Add to the imports at the top: `from dataclasses import dataclass` and `from typing import Literal`.

Add near `NO_STEWARD_NAME` (after line 53):

```python
#: The three apps a person can land in. Values are the wire contract for
#: `AdminPersonOut.default_surface` and `PersonOut.default_surface`; `landingRouteFor` in the
#: SPA maps them to routes, so this list and that map are the two halves of one decision.
SURFACES: tuple[str, ...] = ("admin", "journal", "feed")


class UnknownSurfaceError(Exception):
    """A landing surface that is not one of `SURFACES`."""


@dataclass(frozen=True)
class PersonJournal:
    """One journal a person has a relationship with, and which relationship it is."""

    journal: Journal
    relation: Literal["writes", "reads"]
```

Add these three functions after `list_people` (line 207):

```python
def person_journals(session: Session, person_id: str) -> list[PersonJournal]:
    """Every journal this person writes or may read, oldest journal first.

    The same "writes or is granted" set `journals/service.py::list_journals` returns to the
    person themself, in the same order — so the Steward's admin screen names a family's
    journals in the order that person's own header switcher does. Two lists of the same thing
    in two different orders is how a helper on the phone and an elder on the iPad end up
    describing different journals with the same words.

    A person can appear in both legs only through a self-grant, which `grant_viewer` refuses
    (`SelfGrantError`); `writes` wins here regardless, so a legacy row cannot produce a
    duplicate.
    """
    has_grant = (
        sa.select(Grant.journal_id)
        .where(Grant.journal_id == Journal.id, Grant.person_id == person_id)
        .exists()
    )
    journals = (
        session.execute(
            sa.select(Journal)
            .where(sa.or_(Journal.journaler_person_id == person_id, has_grant))
            .order_by(Journal.created_at.asc())
        )
        .scalars()
        .all()
    )
    return [
        PersonJournal(
            journal=journal,
            relation="writes" if journal.journaler_person_id == person_id else "reads",
        )
        for journal in journals
    ]


def person_roles(person: Person, journals: Sequence[PersonJournal]) -> list[str]:
    """Every role this person holds, most-defining first.

    Order is `journaler`, `viewer`, `steward` — the same order `admin/people.ts::ROLE_ORDER`
    sorts the people list by, and for the same reason: the family is here because somebody
    writes. It is deliberately NOT a cascade. `_person_role`, which this replaces, returned
    "steward" before it looked at anything else, which is why a Steward who also writes was
    invisible as a writer on every screen.

    Takes the already-computed journals rather than a session, so a caller rendering a list of
    people runs one query per person, not two.
    """
    roles = []
    if any(entry.relation == "writes" for entry in journals):
        roles.append("journaler")
    if any(entry.relation == "reads" for entry in journals):
        roles.append("viewer")
    if person.is_steward:
        roles.append("steward")
    return roles


def set_default_surface(session: Session, *, person_id: str, surface: str | None) -> Person:
    """Record which app this person opens first. `None` clears it back to "work it out".

    Only checks that the name is a known surface — deliberately *not* that this person can
    currently reach it. Access changes (a grant revoked, a journal not yet created) and a
    stored surface has to degrade at read time, in `landingRouteFor`, or a family would have
    to remember to come back here and fix a setting they cannot see is now wrong.
    """
    person = get_person(session, person_id)
    if surface is not None and surface not in SURFACES:
        raise UnknownSurfaceError("We don't know that screen.")
    person.default_surface = surface
    session.commit()
    logger.info("Person %s now opens %s first", person_id, surface or "whatever fits")
    return person
```

`Sequence` is already imported from `collections.abc` at the top of this module.

### Step 4 — Schemas

**Model:** sonnet — additive Pydantic models; every field and its `Literal` domain is below.

Modify `backend/src/evertold/api/schemas.py`.

Insert directly above `AdminPersonOut` (line 138):

```python
class PersonJournalOut(BaseModel):
    """One journal a person has a relationship with, and which relationship it is.

    `relation` is the whole point: `AdminPersonOut.journal_id` cannot distinguish "the journal
    they write" from "a journal they were invited to read", and every screen that guessed got
    it wrong for somebody.
    """

    journal_id: str
    journal_title: str
    journaler_display_name: str
    relation: Literal["writes", "reads"]
```

Replace `AdminPersonOut`'s `role` / `journal_id` block (lines 145-147) with:

```python
    # Every role this person holds, most-defining first: journaler, viewer, steward. A person
    # can hold two or three of them — that is the whole feature.
    roles: list[Literal["steward", "journaler", "viewer"]]
    # Every journal they write or may read. `role`/`journal_id` below describe only the first
    # of these relationships; this is the honest list.
    journals: list[PersonJournalOut]
    # Which app they open first, or null for "work it out from what they hold".
    default_surface: Literal["admin", "journal", "feed"] | None
    # --- primary-relationship fields, kept for callers not yet reading `roles`/`journals` ---
    # The *primary* role, by the historical steward-first cascade. Kept because the Steward's
    # people list sorts and links off it; describe a person with `roles`, not with this.
    role: Literal["steward", "journaler", "viewer"]
    # The journal that primary role concerns: the one they write, else the first they may
    # read. Use `journals` to find a specific relationship — a Steward who also writes has a
    # `role` of "steward" and this will still be their own journal.
    journal_id: str | None
```

Add after `AdminContactPatch` (line 258):

```python
class SurfaceUpdate(BaseModel):
    """Which app this person opens first. `null` clears it back to "work it out"."""

    default_surface: Literal["admin", "journal", "feed"] | None = None
```

### Step 5 — Admin route rewrite

**Model:** sonnet — replaces two small helpers with one, plus a route modelled on
`patch_cadence`; `test_admin_people_roles.py` pins every branch.

Modify `backend/src/evertold/api/admin.py`.

1. Add `PersonJournalOut` and `SurfaceUpdate` to the `from evertold.api.schemas import (...)`
   block (alphabetical).
2. **Delete** `_person_role` (lines 121-124) and replace `_admin_person_out` (lines 127-143)
   with:

```python
def _admin_person_out(db: Session, person: Person) -> AdminPersonOut:
    """A person as the Steward's screens see them — every relationship, not the first one.

    `service.person_journals` replaces both a `.first()` on the journal they write and a
    `.limit(1)` on their grants. Those two truncations were the whole of item 1 in
    `docs/FUTURE-IDEAS.md`: a person with two relationships was displayed with one, so a
    Steward who also wrote a journal had no writer's screen anywhere in the admin surface.

    `role` and `journal_id` keep their historical meanings and are documented on the schema as
    the *primary* relationship. Do not "fix" them here — callers still read them, and phase 4
    of `plans/multi-role-people/` migrates those callers to `roles`/`journals` deliberately.
    """
    journals = service.person_journals(db, person.id)
    roles = service.person_roles(person, journals)
    written = next((entry for entry in journals if entry.relation == "writes"), None)
    links = links_for(db, person.id)
    return AdminPersonOut(
        id=person.id,
        display_name=person.display_name,
        is_steward=person.is_steward,
        email=person.email,
        roles=roles,
        journals=[
            PersonJournalOut(
                journal_id=entry.journal.id,
                journal_title=entry.journal.title,
                journaler_display_name=entry.journal.journaler_display_name,
                relation=entry.relation,
            )
            for entry in journals
        ],
        default_surface=person.default_surface,
        role="steward" if person.is_steward else ("journaler" if written else "viewer"),
        journal_id=written.journal.id if written else (journals[0].journal.id if journals else None),
        device_count=len(service.list_devices(db, person.id)),
        latest_link_state=link_state(links[0]) if links else None,
        **all_preferences(person),
    )
```

3. Add the route directly after `patch_person_contact` (after line 423):

```python
@router.patch("/people/{person_id}/surface")
def patch_person_surface(
    person_id: str, payload: SurfaceUpdate, current: StewardDep, db: DbDep
) -> AdminPersonOut:
    """Which app this person opens first, when they hold more than one role.

    Steward-only like the rest of this router: an elder never opens a settings screen
    (UX-PRINCIPLES §15), and this is the one setting that decides what they see when they tap
    the icon on their home screen.

    Not folded into `PATCH /people/{id}/contact`: that route is set-only over
    `model_fields_set` so that omitting a field leaves it alone, and `default_surface`'s
    `null` is a *meaningful* value ("clear it"), which that idiom cannot express.
    """
    person = service.set_default_surface(
        db, person_id=person_id, surface=payload.default_surface
    )
    logger.info(
        "Steward %s set person %s's landing surface to %s",
        current.person.id,
        person_id,
        payload.default_surface or "auto",
    )
    return _admin_person_out(db, person)
```

4. Remove the now-unused `Grant` import from the `from evertold.models import (...)` line if
   nothing else in the module uses it — `_journaler_display_name_for_link` still does, so keep
   it. Run `uv run ruff check src` to confirm.

### Step 6 — Error mapping

**Model:** haiku — two mechanical edits.

Modify `backend/src/evertold/main.py`: add `UnknownSurfaceError` to the
`from evertold.people.service import (...)` block, and to `_ERROR_MAP` after the
`SelfGrantError` entry:

```python
    (UnknownSurfaceError, 400, "We don't know that screen."),
```

### Step 7 — Backend tests

**Model:** haiku — the cases, their setup and their expectations are fully enumerated below.

Create `backend/tests/test_admin_people_roles.py`, using the `client` / `app_db` fixtures and
the steward-session helper already used by `backend/tests/test_admin_api.py`.

## Tests

Fixtures: `backend/tests/conftest.py` (`db_session`, `client`, `app_db`); factories from
`backend/tests/factories.py`.

| Test name | Setup | Expected result |
|---|---|---|
| `test_pure_journaler_shape_unchanged` | Journaler J with a journal | `roles == ["journaler"]`; one `journals` entry, `relation == "writes"`; `role == "journaler"`; `journal_id` is their journal; `default_surface is None` |
| `test_pure_viewer_shape_unchanged` | Viewer V granted on journal A | `roles == ["viewer"]`; one entry, `relation == "reads"`; `role == "viewer"`; `journal_id == A` |
| `test_steward_who_also_writes` | Steward S, plus a `Journal` with `journaler_person_id = S` | `roles == ["journaler", "steward"]`; one `writes` entry; `role` stays `"steward"`; `journal_id` is S's own journal, **not** null |
| `test_journaler_who_also_reads` | Journaler J on journal A, granted on journal B | `roles == ["journaler", "viewer"]`; two entries, A `writes` then B `reads` (or by journal `created_at`); `journal_id == A` |
| `test_viewer_with_two_grants_lists_both` | V granted on A and B | `len(journals) == 2` — the `.limit(1)` regression |
| `test_steward_with_no_journal_and_no_grant` | Bare Steward | `roles == ["steward"]`; `journals == []`; `journal_id is None` |
| `test_journals_ordered_by_journal_created_at` | B created before A; V granted on both | B precedes A, matching `GET /api/journals` for that person |
| `test_set_surface_persists_and_echoes` | Any person | `PATCH /api/admin/people/{id}/surface {"default_surface": "journal"}` → 200, body `default_surface == "journal"`, column set |
| `test_set_surface_null_clears` | Person with `default_surface = "feed"` | `PATCH` with `null` → `default_surface is None` |
| `test_set_surface_rejects_unknown` | — | `PATCH` with `"dashboard"` → 422 (Pydantic `Literal`), column unchanged |
| `test_set_surface_not_validated_against_access` | Viewer with no grants at all | `PATCH` with `"feed"` → 200 and persisted; degradation is `landingRouteFor`'s job, asserted in phase 2 |
| `test_set_surface_requires_steward` | Signed in as the Journaler | 403 |
| `test_set_surface_unknown_person` | — | 404 |
| `test_migration_matches_metadata` (existing) | — | Still passes after the new column + migration |

## Verification

```powershell
cd backend; uv run alembic upgrade head
cd backend; uv run alembic downgrade -1; uv run alembic upgrade head
cd backend; uv run pytest tests/test_admin_people_roles.py tests/test_migrations.py -x -q
cd backend; uv run pytest tests/test_admin_api.py tests/test_admin_grants.py tests/test_models.py -q
cd backend; uv run ruff check src tests
```

The explicit downgrade/upgrade round-trip is the migration invariant in `CLAUDE.md`:
"Migrations must be reversible or back up the SQLite file before running."
