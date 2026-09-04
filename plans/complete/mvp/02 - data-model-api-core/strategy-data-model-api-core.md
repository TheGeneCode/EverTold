# Strategy: Data model & API core (MVP phase 2)

## Overview

Implement the full v1 schema from `docs/ARCHITECTURE.md` (§Data model), the sync
conventions (UUIDv7 ids, per-row `rev`, tombstones), the session-cookie auth core, the
visibility predicate, and the journal/entry REST API — so every later MVP phase builds on
final-shape data. No UI beyond surfacing the schema revision on the existing health page.
The work is phased because it spans 15 tables, an FTS5 virtual table with triggers, and
three architectural layers (models, services, API) — far past a single
`/implement-plan` session. Each phase below is sized to complete in one session
(≤8 steps, roughly ≤450 new lines, most of them mechanical declarations or parametrized
tests), so a token/time-limit kill loses at most one phase. The analogous prior build is
`plans/complete/scaffolding/` (strategy + 4 phase files, same format).

**Binding references:** `docs/ARCHITECTURE.md` (§Data model is the column-level source of
truth — do not invent columns), `docs/plan-notes.md` (hard-won constraints; phases below
respect all of them), `GLOSSARY.md` (exact terms), `plans/mvp/phase-02-data-model-api-core.md`
(the originating prompt).

## Stack decisions

| Concern | Choice | Why |
|---|---|---|
| UUIDv7 generation | `uuid6` PyPI package (`uuid6.uuid7()`), wrapped in `new_id()` | Python 3.13 stdlib has no `uuid.uuid7()` (lands in 3.14). `uuid6` is the canonical, tiny backport; ids stay client-generatable (JS `uuidv7` npm pkg later). |
| Datetime storage | `UTCDateTime` TypeDecorator: **rejects naive input**, stores naive-UTC in SQLite, returns aware-UTC | SQLite has no tz-aware type; silently mixing naive/aware datetimes is a known silent-failure class. Enforce aware-UTC at the type boundary once. |
| `rev` sequence | Single-row `rev_counter` table; `UPDATE ... SET value = value + 1 ... RETURNING value` inside the write transaction | SQLite has no sequences. WAL single-writer makes the row update race-free; the counter increments atomically with the write it stamps. |
| Applying rev/updated_at | SQLAlchemy `before_flush` session event registered on the session factory in `db.py` | "No table hand-rolls its own": an event is impossible to forget, and the phase-5 sync push path gets the same stamping for free through the same sessions. |
| Circular FKs | `journal.default_audience_id` and `entry.answered_prompt_id` are **plain String columns without FK constraints** (documented in the model) | journal↔audience and entry↔prompt cycles break `metadata.create_all` sorting and SQLite cannot `ALTER TABLE ADD CONSTRAINT` (so `use_alter` is off the table). Integrity is enforced in the service layer. All other FKs are real. |
| Session token hashing | `hashlib.sha256` hexdigest | Session/link tokens are high-entropy random secrets, not passwords — fast hash is correct; argon2 is reserved for the Steward password (phase 3, per ARCHITECTURE §Stack). |
| Unauthorized reads vs writes | Invisible entry → **404** (no existence leak); visible-but-not-yours write → **403** | Standard enumeration defense; the phase-02 prompt's "API tests including 403s" is satisfied by write paths. |
| Property-style leak test | Seeded `random.Random` graph generator + pure-Python oracle, no Hypothesis dep | Deterministic, zero new dependencies, satisfies "random grant/audience graphs never leak". Hypothesis can be introduced later if the suite grows. |
| Enum columns | Python `StrEnum` + `sa.Enum(native_enum=False, validate_strings=True)` | Portable TEXT + CHECK on SQLite, typed in Python and Pydantic. |
| Test schema creation | Alembic `command.upgrade(cfg, "head")` per test database (from phase 3 of this strategy onward) | Prod runs migrations at boot (`scripts/entrypoint.sh`); tests exercising the same path catch model↔migration drift and give tests the FTS5 table, which `create_all` cannot build. |

## Architecture overview (backend additions)

```
backend/src/evertold/
  models/
    __init__.py        # re-exports Base + every model + every StrEnum
    base.py            # Base, UTCDateTime, utcnow(), new_id(), SyncMixin, RevCounter
    people.py          # Person, DeviceSession, LinkToken
    journal.py         # Journal, Grant, Audience, AudienceMember
    entry.py           # Entry, EntryShare
    prompt.py          # Prompt, ReservoirPrompt
    misc.py            # LifeFact, Notification, EmailJob, SyncOp
  sync/
    __init__.py
    revision.py        # next_rev(), before_flush listener, soft_delete(), restore()
  auth/
    __init__.py
    tokens.py          # hash_token()
    deps.py            # CurrentPerson, get_current_person FastAPI dependency
  journals/
    __init__.py
    visibility.py      # visible_entry_filter(person) — THE predicate
    service.py         # entry/journal write+read service (shared by phase-5 sync push)
  jobs/
    __init__.py
    purge.py           # purge_expired_trash() stub, disabled by default
  api/
    journals.py        # GET /api/journals
    entries.py         # entries CRUD/publish/visibility/trash/restore
    schemas.py         # Pydantic request/response models
  dev_seed.py          # dev fixture Steward + session (flag-gated)
backend/alembic/versions/
  XXXX_v1_schema.py    # all 15 tables + rev_counter + entry_fts + triggers
backend/tests/
  factories.py         # make_person/make_journal/make_audience/make_entry/login_as
  test_models.py, test_sync_conventions.py, test_migrations.py, test_auth.py,
  test_visibility.py, test_visibility_property.py, test_journals_api.py,
  test_entries_api.py, test_purge.py
```

## Infrastructure to reuse

| Source | What to reuse |
|---|---|
| `backend/src/evertold/db.py` | `build_engine()` / `get_engine()` / `get_session()` — never build an engine elsewhere (plan-notes rule); the session factory is where the flush listener registers. |
| `backend/src/evertold/config.py` | `Settings` + `get_settings()`; new flags follow the existing pattern (env prefix `EVERTOLD_`, blank-Path validator precedent). |
| `backend/tests/conftest.py` | `_app_client()` cache-clearing pattern and `client` fixture — extend, don't re-roll. |
| `backend/alembic/env.py` | Already calls `build_engine()`; only `target_metadata` changes. |
| `frontend/src/lib/health.ts` + `strings.ts` | Health page wiring pattern (typed mirror of the backend report, copy in `strings.ts`). |
| `justfile` | `just migrate`, `just lint-api`, `just test-api`, `just test-web`, `just check` — append-only. |

## Phase breakdown

| Phase | Plan file | Name | Deliverable | Depends on |
|---|---|---|---|---|
| 1 | `data-model-api-core-phase-01.md` | ORM models | Full 15-table SQLAlchemy model package + enums, `create_all` smoke test | — |
| 2 | `data-model-api-core-phase-02.md` | Sync conventions | rev counter, `before_flush` stamping, soft-delete/restore helpers, hard unit tests | 1 |
| 3 | `data-model-api-core-phase-03.md` | Migration, FTS5, dev seed | Reversible v1 migration incl. `entry_fts` + triggers; flag-gated dev Steward seed; health page shows schema revision; tests run on migrated DBs | 2 |
| 4 | `data-model-api-core-phase-04.md` | Auth core + visibility predicate | Cookie→session→person dependency; `visible_entry_filter()`; truth-table tests | 3 |
| 5 | `data-model-api-core-phase-05.md` | Entry service + REST API | Service layer + journals/entries endpoints, happy-path API tests | 4 |
| 6 | `data-model-api-core-phase-06.md` | Hardening & stubs | 403/404/409 matrix, property-style leak test, purge stub, docs/env updates | 5 |

Each phase is sized to finish in one `/implement-plan` session. Phases 1 and 3 exceed 400
lines on paper but are dominated by mechanical column declarations / their migration
mirror; genuinely novel logic per phase stays small.

## Deferred / out of scope for v1 (this feature)

- Claim/invite link creation, Steward admin, audience management UI — phase 3 of the MVP.
- Sync endpoints (`/api/sync/pull|push`) — MVP phase 5; this feature only guarantees the
  service layer and conventions they will reuse.
- FTS5 **search queries** — MVP phase 9; only the virtual table + triggers land now.
- Scheduling the purge job (APScheduler) — the stub function ships disabled; wiring is a
  later ops decision.
- Any styling or UI beyond the health page's schema-revision line.

## End-to-end verification (after phase 6)

1. `just check` — both stacks lint + test clean, 0 warnings.
2. `cd backend; uv run alembic upgrade head` then `uv run alembic downgrade base` then
   `upgrade head` again on a scratch `EVERTOLD_DATA_DIR` — proves reversibility.
3. `EVERTOLD_DEV_SEED=1 just dev-api`, then with cookie
   `evertold_session=dev-steward-token`: `GET /api/journals` → `[]`;
   `GET /api/health` → contains `schema_revision`.
4. Full CRUD smoke through curl/httpie as the seeded Steward's journaler fixture (phase-06
   plan lists the exact sequence).
