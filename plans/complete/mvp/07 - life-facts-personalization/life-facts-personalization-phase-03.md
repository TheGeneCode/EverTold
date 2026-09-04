# Plan: Life facts & personalization — Phase 3: Life-fact schema, service & REST

## Notes for future plans (from phase 2)

- **Fan-out substitutes a member's *name* as inert text, after stripping `{`/`}`/`[`/`]`**
  (`template._NAME_METACHARS`). A fact name is never re-templated — a sibling named `"{name}"`
  renders as literal `"name"`, not the journal owner. **Phase 7's TS `expand` must replicate
  this strip**, and any new fixture case for it goes in `shared/template-cases.json` first.
  `FanoutInstance.fact_name` keeps the *original* name (provenance); only `text` is stripped —
  do not assume `fact_name` appears verbatim in `text`.
- **`expand` never re-sorts.** It emits one instance per member in `context.collection(relation)`
  order. That order is `build_context`'s job (oldest-birth-year first, unknown last, then
  casefold(name), then id — `facts._sort_key`). **Phase 5 must pass a context built through
  `build_context`**, not a hand-assembled one, or fan-out order becomes undefined.
- **Two different `{each X}` relations in one template is refused, not cross-producted**
  (`relation=None`, `missing={"multiple_collections"}`, `instances=()`). An empty or unknown
  collection returns `relation` set with `instances=()`, `resolved=False`, `missing={relation}`.
  **Phase 6 preview / phase 7 UI must render both as kind copy** ("you can't mix collections",
  "you haven't told us about any … yet"), never queue anything.
- **`shared/template-cases.json` is the cross-language contract.** Phase 7's TS engine runs the
  *same* file via `template.conformance.test.ts`. Edit the fixture, then make both stacks pass —
  never edit one engine to match the other. `test_fixture_covers_every_grammar_token` fails if a
  new grammar token (a phase-5 scalar, say) ships without a fixture case.
- **Mis-cased tokens leak.** `_TOKEN`'s groups are `[a-z_]+`, case-sensitive, so `{each Sibling}`
  matches nothing and `render` passes the raw `{`/`}` straight through (`resolved=True`, no
  signal). Pre-existing phase-1 tokenizer behaviour, documented in
  `test_template_fanout_edge_cases.py`. **Phase 6 compose validation should reject a template
  whose rendered text still contains `{`/`}`** rather than queue it.
- **The `requires_facts` vocabulary is pinned** to
  `{name, birth_year, hometown, spouse, spouse_name, sibling, child}`
  (`test_seed_requires_facts_vocabulary`). Phase 5 maps these onto `FactContext` fields; adding a
  token means updating that set *and* the phase-5 mapping together.

## Phase Context

Phase 3 of 8. Phases 1–2 built the pure engine (`agemath.py`, `facts.py`, `template.py`) and
the shared conformance fixture. `build_context` already reads `fact.role` and `fact.status`
defensively via `getattr`; this phase makes those columns real.

This phase adds the three `life_fact` columns, a reversible migration, the `facts/service.py`
domain layer with the same guard rules entries and prompts use, and the REST surface: Journaler
CRUD, Steward admin CRUD, Viewer suggest, and Steward/Journaler confirm.

Run this after `life-facts-personalization-phase-01.md` (phase 2 is independent of it and may
be done in either order). Sized for one `/implement-plan` session; if a limit interrupts the
run, just re-run `/implement-plan` — it resumes from its checkpoint file.

See `plans/life-facts-personalization/strategy-life-facts-personalization.md` for why `role`
is a column rather than a `Relation` value.

## Context

`LifeFact` has shipped in the v1 schema since phase 2 of the MVP but nothing has ever written
one. This phase gives it an owner: the Journaler answering a gentle guided form, the Steward
administering it, and a Viewer suggesting a fact somebody has to confirm before it can change
what an elder is asked.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| `LifeFact`, `LifeFactKind`, `Relation` (columns to extend) | `backend/src/evertold/models/misc.py:14-42` |
| Portable enum column with a real CHECK | `from evertold.models.base import enum_type` |
| Sync columns | `SyncMixin` in `backend/src/evertold/models/base.py:72` |
| Soft delete / restore — the only legal delete | `from evertold.sync.revision import restore, soft_delete` |
| Guard oracle (404 vs 403), error types | `from evertold.journals.service import ConflictStateError, ForbiddenError, NotFoundError, _require_journaler` |
| Service shape to imitate (pure functions over a `Session`, no HTTP) | `backend/src/evertold/prompts/service.py` |
| Steward-writes-as-journaler pattern | `backend/src/evertold/api/admin.py:303-366` |
| Grant lookup for "may this Viewer suggest here?" | `from evertold.models import Grant` — see `sync/service.py::_reachable_journal_ids` |
| Additive migration with a named FK under SQLite batch alter | `backend/alembic/versions/819bec268b5c_add_prompt_reservoir_prompt_id.py` |
| Role constants | `from evertold.prompts.facts import ROLE_HOMETOWN, ROLE_SELF` (phase 1) |
| Router registration | `backend/src/evertold/api/__init__.py` |

## Approach

Three columns, one migration: `role` (nullable String, indexed — the singleton slot key),
`status` (`LifeFactStatus` enum, NOT NULL, server default `confirmed`), and
`suggested_by_person_id` (nullable FK to `person`, records who proposed an unconfirmed fact).
All three are additive; the `status` server default means existing rows (there are none in
practice, but the migration must be honest) upgrade to `confirmed` and the downgrade is a
plain column drop.

`role` is enforced in the *service*, not by a CHECK: the legal values are `self` and
`hometown`, and a future singleton slot should not require a table rebuild. The service
enforces one live holder per role per journal by reusing the existing holder rather than
raising — a Steward re-answering "When were you born?" is correcting, not creating.

Viewer suggestions land as ordinary rows with `status='suggested'`, so they sync and soft-delete
like everything else and `build_context` (phase 1) already excludes them from every render.
Confirming is a status flip, which is a normal `rev`-stamped write.

## Implementation Steps

### Step 1 — Extend `LifeFact` in `backend/src/evertold/models/misc.py`
**Model:** opus — a NOT NULL enum column added to a syncable table; the default/server-default split is exactly the kind of silent-failure detail this tier exists for.

Add above `LifeFact`:

```python
class LifeFactStatus(StrEnum):
    """Whether a fact may personalize prompts yet.

    A Viewer can *suggest* ("I think Nan's sister was called Ruth") but only the Journaler or
    the Steward can confirm. Unconfirmed facts sync so they can be reviewed, but
    `prompts.facts.build_context` excludes them, so a well-meant guess never rewrites what an
    elder is asked.
    """

    confirmed = "confirmed"
    suggested = "suggested"
```

Add to the `LifeFact` class body, after `relation`:

```python
    # Singleton slot key: "self" (the Journaler) or "hometown". Deliberately a plain
    # indexed String rather than an enum with a CHECK — the legal set is validated in
    # `facts/service.py`, and adding a future slot must not require a SQLite table rebuild.
    role: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
```

and after `details`:

```python
    status: Mapped[LifeFactStatus] = mapped_column(
        enum_type(LifeFactStatus),
        nullable=False,
        default=LifeFactStatus.confirmed,
        server_default=LifeFactStatus.confirmed.value,
    )
    # Who proposed it, when it arrived as a suggestion. Kept after confirmation so the
    # Steward can see a fact came from a family member rather than the elder.
    suggested_by_person_id: Mapped[str | None] = mapped_column(ForeignKey("person.id"))
```

Export `LifeFactStatus` from `backend/src/evertold/models/__init__.py` (import line and
`__all__`, keeping `__all__` alphabetical).

### Step 2 — Create the migration
**Model:** opus — schema change under the "migrations must be reversible" invariant; the server_default and named FK must be right the first time.

`backend/alembic/versions/<rev>_add_life_fact_role_status.py`, with
`down_revision = "819bec268b5c"` (confirm with `uv run alembic heads` first — if a later
revision exists, chain from that instead).

`upgrade()`:
- `op.add_column("life_fact", sa.Column("role", sa.String(), nullable=True))`
- `op.create_index(op.f("ix_life_fact_role"), "life_fact", ["role"], unique=False)`
- `op.add_column("life_fact", sa.Column("status", sa.String(), nullable=False, server_default="confirmed"))`
- `op.add_column("life_fact", sa.Column("suggested_by_person_id", sa.String(length=36), nullable=True))`
- inside `with op.batch_alter_table("life_fact") as batch:` — `batch.create_check_constraint("ck_life_fact_status", "status IN ('confirmed', 'suggested')")` and
  `batch.create_foreign_key("fk_life_fact_suggested_by_person_id", "person", ["suggested_by_person_id"], ["id"])`

`downgrade()`: drop the constraint and FK inside a batch block, drop the index, drop the three
columns. Docstring must state that the change is additive and therefore reversible without a
data backup.

### Step 3 — Create `backend/src/evertold/facts/service.py` (with `__init__.py`)
**Model:** opus — guards, the singleton-role upsert rule, and the suggest/confirm authority split are all correctness decisions.

New package `backend/src/evertold/facts/` (`__init__.py` empty, matching `journals/`).

Module docstring: mirrors `prompts/service.py` — pure functions over a `Session`, no HTTP, so
the REST routers *and* phase 4's sync push path inherit one set of rules.

Public surface:

```python
LEGAL_ROLES: frozenset[str] = frozenset({ROLE_SELF, ROLE_HOMETOWN})

def list_facts(session, journal_id, *, include_suggested: bool = True) -> list[LifeFact]
    """Every live fact in a journal, ordered by role then relation then the phase-1 sort key.
    System function: no guard, callers guard."""

def confirmed_facts(session, journal_id) -> list[LifeFact]
    """Only what may personalize a prompt. The single input to `prompts.facts.build_context`."""

def get_fact(session, person_id, journal_id, fact_id, *, allow_trashed=False) -> LifeFact
    """`_require_journaler`, then a journal-scoped lookup. Unknown id and wrong journal are
    the same NotFound, exactly as `prompts.service._require_prompt` does."""

def upsert_fact(
    session, person_id, journal_id, *,
    kind: LifeFactKind, name: str,
    role: str | None = None, relation: Relation | None = None,
    birth_year: int | None = None, death_year: int | None = None,
    start_year: int | None = None, end_year: int | None = None,
    details: dict[str, Any] | None = None,
    fact_id: str | None = None,
    status: LifeFactStatus = LifeFactStatus.confirmed,
    suggested_by_person_id: str | None = None,
) -> LifeFact

def update_fact(session, person_id, journal_id, fact_id, *, fields: dict[str, Any]) -> LifeFact

def trash_fact(session, person_id, journal_id, fact_id) -> LifeFact
    """Soft delete into the 30-day trash. Idempotent, never a hard delete."""

def restore_fact(session, person_id, journal_id, fact_id) -> LifeFact

def suggest_fact(session, person_id, journal_id, *, kind, name, relation=None, role=None,
                 birth_year=None, fact_id=None) -> LifeFact
    """A Viewer proposes a fact. Requires a grant on this journal, NOT journaler rights."""

def confirm_fact(session, person_id, journal_id, fact_id) -> LifeFact
    """Journaler or Steward turns a suggestion into a fact. Idempotent."""

def dismiss_suggestion(session, person_id, journal_id, fact_id) -> LifeFact
    """Soft-delete an unconfirmed suggestion. Refuses a confirmed fact (ConflictStateError)
    so 'no thanks' can never quietly bin a real fact."""
```

Rules the implementation must enforce, each with its own test:

1. **`upsert_fact` validates `role`.** A role outside `LEGAL_ROLES` raises
   `ConflictStateError("We don't know what to do with that kind of detail.")`.
2. **A role is a singleton.** When `role` is set and a live fact already holds it in this
   journal, that row is updated in place and returned — the caller never gets a second
   `self`. `fact_id`, when supplied and different, is ignored in that case and logged.
3. **`name` is stripped and must be non-empty** after stripping; empty raises
   `ConflictStateError("A detail needs a name.")`.
4. **Years are sanity-checked, not clamped.** A `birth_year` failing
   `agemath.is_plausible_birth_year` raises `ConflictStateError("That year doesn't look
   right — please check it.")`. A `death_year` before `birth_year`, or an `end_year` before
   `start_year`, raises `ConflictStateError("Those years are the wrong way round.")`.
5. **`suggest_fact` requires a grant, not journaler rights.** Add a private
   `_require_reader(session, person_id, journal_id)` that raises `NotFoundError` when the
   person holds neither the journal nor a `Grant` on it — the same "invisible looks
   nonexistent" rule entries use.
6. **`confirm_fact` requires journaler rights** (`_require_journaler`); the Steward's admin
   router reaches it by passing the journal's own `journaler_person_id`, exactly as the
   prompt admin routes do.
7. **`fact_id` passthrough** exists on `upsert_fact` and `suggest_fact` so phase 4's sync push
   can use the client-minted id, mirroring `prompts.service.compose_custom`'s `prompt_id`.

Every mutating function ends with `session.commit()` and a `logger.info` line, matching
`prompts/service.py`.

### Step 4 — Add life-fact schemas to `backend/src/evertold/api/schemas.py`
**Model:** sonnet — mechanical Pydantic models modelled on `PromptOut`/`PromptComposeIn` directly above them.

Append after `PromptReorderIn`:

- `LifeFactOut(BaseModel)` — `model_config = ConfigDict(from_attributes=True)`; fields
  `id, journal_id, kind, role, relation, name, birth_year, death_year, start_year, end_year,
  details, status, suggested_by_person_id, created_at, updated_at, deleted_at, rev`.
- `LifeFactCreate(BaseModel)` — `kind: LifeFactKind`, `name: str = Field(min_length=1,
  max_length=120)` with the same strip-then-validate `field_validator` as `PromptComposeIn`,
  `role: str | None = None`, `relation: Relation | None = None`, the four year fields as
  `int | None = Field(default=None, ge=1800, le=3000)`, `details: dict[str, Any] = Field(default_factory=dict)`.
- `LifeFactPatch(BaseModel)` — every field optional; a `model_validator(mode="after")`
  rejecting an all-`None` patch with "There is nothing to change here." (mirrors `EntryPatch`).
- `LifeFactSuggestIn(BaseModel)` — `kind`, `name`, `relation`, `role`, `birth_year` only. A
  Viewer proposing a `details` blob is not a v1 need and is the widest input surface here.

Import `LifeFactKind`, `LifeFactStatus`, `Relation` from `evertold.models` at the top of the
file alongside the existing model imports.

### Step 5 — Create `backend/src/evertold/api/facts.py`
**Model:** opus — the Viewer-suggest route is the one place in this feature where a non-journaler writes, so its guard choice is security-relevant.

New router (no prefix, mounted like `prompts.py`), routes:

| Method | Path | Caller | Service call |
|---|---|---|---|
| `GET` | `/journals/{journal_id}/facts` | Journaler | `_require_journaler` then `list_facts` |
| `POST` | `/journals/{journal_id}/facts` | Journaler | `upsert_fact` (201) |
| `PATCH` | `/facts/{fact_id}` | Journaler | resolve journal from the fact, then `update_fact` |
| `POST` | `/facts/{fact_id}/trash` | Journaler | `trash_fact` |
| `POST` | `/facts/{fact_id}/restore` | Journaler | `restore_fact` |
| `POST` | `/journals/{journal_id}/facts/suggest` | **Viewer** | `suggest_fact` (201) |
| `POST` | `/facts/{fact_id}/confirm` | Journaler | `confirm_fact` |

Add a module-level `_fact_journal(db, fact_id) -> Journal` helper mirroring
`prompts_service.journal_for_prompt`, so the per-fact routes resolve the journal from the row
rather than trusting a path parameter.

Register in `backend/src/evertold/api/__init__.py` next to the prompts router.

### Step 6 — Add Steward fact routes to `backend/src/evertold/api/admin.py`
**Model:** sonnet — five routes copied from the `# --- prompts ---` block's established pattern, with a named test each.

New `# --- life facts ---` section after `# --- prompts ---`, following the same comment
convention (Steward writes pass the journal's `journaler_person_id`):

- `GET /admin/journals/{journal_id}/facts` → `list_facts(include_suggested=True)`
- `POST /admin/journals/{journal_id}/facts` (201) → `upsert_fact`, `suggested_by_person_id=None`
- `PATCH /admin/facts/{fact_id}` → `update_fact`
- `POST /admin/facts/{fact_id}/confirm` → `confirm_fact`
- `POST /admin/facts/{fact_id}/trash` → `trash_fact`

### Step 7 — Tests
**Model:** haiku — two test files generated directly from the Tests table; `db_session`/`client` fixtures already exist.

`backend/tests/test_facts_service.py` (uses `db_session`, builds people/journals with
`backend/tests/factories.py`) and `backend/tests/test_facts_api.py` (uses `client`, following
`test_prompt_api.py`'s auth setup).

## Tests

| Test name | Setup | Expected result |
|---|---|---|
| `test_upsert_creates_confirmed_fact` | journaler upserts kind=person, role=self, name "Marjorie", birth_year 1942 | row persisted, `status == confirmed`, `rev >= 1` |
| `test_upsert_self_role_is_singleton` | upsert role=self twice with different names | one live `self` row; the second call updated the first, same `id` |
| `test_upsert_hometown_role_is_singleton` | upsert role=hometown twice | one live row |
| `test_upsert_rejects_unknown_role` | `role="favourite_colour"` | `ConflictStateError` |
| `test_upsert_strips_and_rejects_blank_name` | `name="   "` | `ConflictStateError` |
| `test_upsert_rejects_implausible_birth_year` | `birth_year=19` | `ConflictStateError` |
| `test_upsert_rejects_death_before_birth` | birth 1942, death 1930 | `ConflictStateError` |
| `test_upsert_accepts_client_minted_id` | `fact_id="0192…"` | row's `id` equals the supplied id |
| `test_upsert_forbidden_for_non_journaler` | another person's journal | `ForbiddenError` or `NotFoundError` per the existing oracle |
| `test_trash_is_soft_and_idempotent` | trash twice | `deleted_at` set once, `rev` bumped once |
| `test_restore_clears_tombstone` | trash then restore | `deleted_at is None` |
| `test_list_facts_excludes_tombstoned` | one live, one trashed | only the live one |
| `test_confirmed_facts_excludes_suggestions` | one confirmed, one suggested | only the confirmed one |
| `test_suggest_creates_suggested_status` | viewer with a grant suggests "Ruth" | `status == suggested`, `suggested_by_person_id` set |
| `test_suggest_requires_a_grant` | a person with no grant | `NotFoundError` (never 403 — invisibility looks like nonexistence) |
| `test_suggest_does_not_personalize` | build a context from `list_facts` output | `build_context` ignores the suggestion |
| `test_confirm_flips_status_and_is_idempotent` | confirm twice | `status == confirmed`, second call bumps no rev |
| `test_confirm_requires_journaler` | a viewer confirms | `ForbiddenError`/`NotFoundError` |
| `test_dismiss_suggestion_soft_deletes` | dismiss a suggestion | `deleted_at` set, status unchanged |
| `test_dismiss_refuses_confirmed_fact` | dismiss a confirmed fact | `ConflictStateError` |
| `test_api_journaler_lists_own_facts` | `GET /api/journals/{id}/facts` as the journaler | 200, list |
| `test_api_stranger_gets_404_not_403` | same GET as an unrelated person | 404 |
| `test_api_create_returns_201` | `POST /api/journals/{id}/facts` | 201, body validates as `LifeFactOut` |
| `test_api_patch_rejects_empty_body` | `PATCH /api/facts/{id}` with `{}` | 422 |
| `test_api_viewer_can_suggest` | viewer with a grant `POST …/facts/suggest` | 201, `status == "suggested"` |
| `test_api_viewer_cannot_create_directly` | viewer `POST …/facts` | 404 |
| `test_api_admin_lists_and_confirms` | steward `GET`/`POST …/confirm` | 200 and `status == "confirmed"` |
| `test_api_admin_routes_reject_non_steward` | journaler hits `/api/admin/facts/…` | 403 |
| `test_migration_round_trips` | `alembic upgrade head` → `downgrade -1` → `upgrade head` | no error; extend `backend/tests/test_migrations.py` |

Shared fixture path: `backend/tests/conftest.py` (`db_session`, `client`, `app_db`) and
`backend/tests/factories.py` for people/journals — no new fixtures needed.

## Verification

```powershell
cd backend
uv run alembic upgrade head
uv run pytest tests/test_facts_service.py tests/test_facts_api.py tests/test_migrations.py -x -q
uv run ruff check src/evertold tests
uv run ruff format --check src/evertold tests
uv run pytest -q
```

Reversibility check (the non-negotiable invariant):

```powershell
cd backend
uv run alembic downgrade -1
uv run alembic upgrade head
```
