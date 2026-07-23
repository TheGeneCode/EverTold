# Plan: Journaler writing experience — Phase 1: Backend (help contact + list ordering)

## Phase Context

Phase 1 of 5. Prior phases delivered the full entry API (`backend/src/evertold/api/entries.py`,
`backend/src/evertold/journals/service.py`) and the Steward admin area.
This phase adds the only two backend capabilities the Journaler screens need that do not yet
exist: a Steward phone number for the "Need help? Call ⟨Steward⟩" footer, and a
written-order sort so My Journal can list newest-written first.
Run this first. Strategy index: `plans/journaler-writing-experience/strategy-journaler-writing-experience.md`.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

## Context

`docs/UX-PRINCIPLES.md` §14 makes the configurable "Need help? Call ⟨Steward⟩" footer binding
on every elder-facing screen, but nothing in the schema stores a phone number. Separately,
`service.list_entries` sorts by `occurred_start DESC` — a memory timeline — while
`occurred_precision` defaults to `unknown`, so a just-written entry sorts below every dated
one. My Journal needs the opposite order.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Person model | `backend/src/evertold/models/people.py` |
| Self-service edit schema | `MePatch` in `backend/src/evertold/api/schemas.py` |
| Self-service edit route | `patch_me` in `backend/src/evertold/api/auth.py` |
| Steward-name lookup | `_steward_name(db)` in `backend/src/evertold/api/auth.py` |
| Entry list service | `list_entries` in `backend/src/evertold/journals/service.py` |
| Entry list route | `list_entries` in `backend/src/evertold/api/entries.py` |
| Latest migration head | `backend/alembic/versions/482aefe8f690_add_person_password_hash.py` |
| Test fixtures | `backend/tests/conftest.py`, `backend/tests/factories.py` |
| Existing entry-list tests | `backend/tests/test_entries_api.py` |

## Approach

Store the phone on `Person`, reusing the existing self-service edit seam: `MePatch` gains a
`phone` field and `patch_me` applies it exactly as it applies `email` (set-only semantics, so
omitting the key leaves the value alone and an explicit null clears it). A new authenticated
`GET /auth/help-contact` returns the first Steward's name and phone, which is what every
elder-facing footer renders — the Journaler must not need admin scope to read it.

For ordering, add an `order` parameter to `list_entries` rather than changing the default.
The existing memory-timeline order is correct for the phase-9 search and phase-8 viewer
surfaces; only My Journal wants written order. Defaulting to `"occurred"` keeps every current
caller and every existing test passing unchanged.

A `phone` column is nullable with no default, so the migration is a plain additive
`ALTER TABLE ADD COLUMN` — reversible, and safe under the "migrations must be reversible"
invariant in `CLAUDE.md`.

## Implementation Steps

### Step 1 — Add `Person.phone`
**Model:** opus — schema change touching a safety invariant (reversible migration).

Modify `backend/src/evertold/models/people.py`. In `class Person`, immediately after the
`email_verified_at` column, add:

```python
    # The number the "Need help? Call ⟨Steward⟩" footer dials (UX-PRINCIPLES §14). Free
    # text, never parsed: families write "555-0134", "+44 7700 900123", or "Sam's mobile"
    # and any of those is a fine thing to show an 80-year-old.
    phone: Mapped[str | None] = mapped_column(String)
```

### Step 2 — Alembic migration
**Model:** opus — migration correctness; a wrong down-revision corrupts the chain.

Create `backend/alembic/versions/<generated_rev>_add_person_phone.py` by running:

```bash
cd backend && uv run alembic revision --autogenerate -m "add person phone"
```

Then hand-verify the generated file contains exactly this and nothing else (autogenerate
sometimes emits spurious `alter_column` noise for SQLite — delete any such lines):

```python
def upgrade() -> None:
    op.add_column("person", sa.Column("phone", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("person", "phone")
```

Confirm `down_revision` is `"482aefe8f690"` (the current head).

### Step 3 — Schemas
**Model:** sonnet — small, fully specified, covered by the Step 6 tests.

Modify `backend/src/evertold/api/schemas.py`:

1. In `PersonOut`, add after `email: str | None`:
   ```python
   phone: str | None
   ```
2. In `MePatch`, replace the class body so it reads:
   ```python
   class MePatch(BaseModel):
       """Self-service edits: the optional email on the claim page, and the Steward's
       help-line phone number."""

       email: str | None = None
       phone: str | None = Field(default=None, max_length=64)

       _check_email = field_validator("email")(normalize_optional_email)

       @field_validator("phone")
       @classmethod
       def _blank_phone_is_none(cls, value: str | None) -> str | None:
           """Blank and whitespace mean "no number", not an empty footer link."""
           if value is None:
               return None
           cleaned = value.strip()
           return cleaned or None
   ```
3. Add a new schema next to `ClaimUnusableOut`:
   ```python
   class HelpContactOut(BaseModel):
       """Who an elder calls when they are stuck (UX-PRINCIPLES §14).

       Every signed-in person may read this — a Journaler needs the footer without any
       admin scope — and it deliberately carries nothing but a name and a number.
       """

       steward_name: str
       phone: str | None
   ```

### Step 4 — `patch_me` handles phone, and add `GET /auth/help-contact`
**Model:** opus — auth-scoped endpoint; who may read it is a security boundary.

Modify `backend/src/evertold/api/auth.py`:

1. Add `HelpContactOut` to the `from evertold.api.schemas import (...)` block.
2. Replace the body of `patch_me` (keeping its existing docstring intro) so both fields are
   handled with the same set-only semantics:
   ```python
       changed = False
       if "email" in payload.model_fields_set:
           current.person.email = payload.email
           changed = True
       if "phone" in payload.model_fields_set:
           current.person.phone = payload.phone
           changed = True
       if changed:
           db.commit()
           logger.info("Updated contact details on person %s", current.person.id)
       return PersonOut.model_validate(current.person)
   ```
3. Add a new route immediately after `patch_me`:
   ```python
   @router.get("/help-contact")
   def help_contact(
       current: CurrentPersonDep,
       db: Annotated[Session, Depends(get_session)],
   ) -> HelpContactOut:
       """The name and number the elder-facing help footer shows.

       Signed-in but not Steward-only on purpose: the Journaler whose screens carry this
       footer has no admin scope, and a footer that 403s is worse than no footer.
       """
       steward = db.execute(
           select(Person)
           .where(Person.is_steward.is_(True))
           .order_by(Person.created_at.asc())
           .limit(1)
       ).scalars().first()
       if steward is None:
           return HelpContactOut(steward_name=_steward_name(db), phone=None)
       return HelpContactOut(steward_name=steward.display_name, phone=steward.phone)
   ```
   `_steward_name` already returns the kind "the person who set this up" fallback, so the
   no-Steward branch stays consistent with the claim page.

### Step 5 — `order` param on the entry list
**Model:** opus — changes a query shape every later screen depends on.

1. Modify `list_entries` in `backend/src/evertold/journals/service.py`:
   - Add a keyword-only parameter after `occurred_to`:
     ```python
     order: str = "occurred",
     ```
   - Extend the docstring with:
     ```
     `order` picks the sort. "occurred" (the default) is a memory timeline: dated entries
     newest-first, undated last. "written" is newest-typed-first, which is what My Journal
     shows — `occurred_precision` defaults to `unknown`, so under "occurred" the entry
     someone just wrote would sort below every dated one.
     ```
   - Replace the `query = query.order_by(...)` call at the end with:
     ```python
     if order == "written":
         query = query.order_by(Entry.created_at.desc(), Entry.id.desc())
     else:
         query = query.order_by(
             sa.case((Entry.occurred_start.is_(None), 1), else_=0),
             Entry.occurred_start.desc(),
             Entry.created_at.desc(),
         )
     ```
     The `Entry.id.desc()` tiebreak matters: `created_at` is second-resolution here, and two
     entries written in the same second must still have a stable order across requests.

2. Modify the `list_entries` route in `backend/src/evertold/api/entries.py`:
   - Add a query parameter after `occurred_to`:
     ```python
     order: Annotated[Literal["occurred", "written"], Query()] = "occurred",
     ```
   - Pass `order=order` through to `service.list_entries`.

`Literal` is already imported in both the router and via `typing` — verify before adding.

### Step 6 — Tests
**Model:** haiku — bulk test generation directly from the Tests table below.

1. Create `backend/tests/test_help_contact.py` with the four help-contact cases.
2. Append the three ordering cases to `backend/tests/test_entries_api.py`.

Follow the existing fixture and client style in `backend/tests/test_entries_api.py` and
`backend/tests/test_auth.py`; do not introduce new fixtures.

## Tests

| Test name | Setup | Expected result |
|---|---|---|
| `test_patch_me_sets_phone` | Signed-in Steward; `PATCH /auth/me` with `{"phone": "555-0134"}` | 200; `phone == "555-0134"`; `email` unchanged |
| `test_patch_me_blank_phone_becomes_null` | Steward with a phone; PATCH `{"phone": "   "}` | 200; `phone is None` |
| `test_patch_me_omitting_phone_leaves_it` | Steward with a phone; PATCH `{"email": "a@b.c"}` | 200; `phone` still set — omission is not a clear |
| `test_patch_me_explicit_null_clears_phone` | Steward with a phone; PATCH `{"phone": null}` | 200; `phone is None` |
| `test_help_contact_returns_steward_name_and_phone` | Steward with `phone="555-0134"`, signed in as that Steward | 200; `{"steward_name": "...", "phone": "555-0134"}` |
| `test_help_contact_readable_by_a_journaler` | Journaler session (no admin scope) | 200, not 403 — the footer must render for them |
| `test_help_contact_requires_a_session` | No cookie | 401 |
| `test_help_contact_phone_null_when_unset` | Steward who never set a phone | 200; `phone is None` |
| `test_list_entries_written_order` | Journal with 3 entries; only the *oldest-created* has an `occurred_start`; `GET ?order=written` | Newest-created first — the dated one is last |
| `test_list_entries_default_order_unchanged` | Same fixture; `GET` with no `order` | Dated entry first, undated after — the existing behaviour |
| `test_list_entries_rejects_unknown_order` | `GET ?order=sideways` | 422 from FastAPI's `Literal` validation |

Shared fixtures: `backend/tests/conftest.py` and `backend/tests/factories.py`.

## Verification

```bash
cd backend
uv run alembic upgrade head
uv run pytest tests/test_help_contact.py tests/test_entries_api.py tests/test_migrations.py -x -q
uv run pytest -n auto -q
uv run ruff check src tests
```

`tests/test_migrations.py` is included deliberately: it round-trips the migration chain, so it
is what proves the new revision's `downgrade` actually works.
