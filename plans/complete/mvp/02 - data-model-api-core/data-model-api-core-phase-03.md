# Plan: Data model & API core — Phase 3: Migration, FTS5, dev seed, health wiring

## Phase Context

Phase 3 of 6. Phases 1–2 delivered the model package and the rev/tombstone machinery;
tests still build schema via `create_all`. This phase ships the real (reversible) Alembic
migration including the `entry_fts` FTS5 table + triggers, switches the test fixtures to
run migrations (the same path prod boots through), adds the flag-gated dev Steward seed,
and surfaces the schema revision on the health page.
Run after `data-model-api-core-phase-02.md` is complete and green.
Sized for one `/implement-plan` session; re-run `/implement-plan` to resume if interrupted.

## Context

`scripts/entrypoint.sh` runs `alembic upgrade head` at every boot and restart-loops on
failure (deliberate, per `docs/plan-notes.md`) — so this migration must be correct and
reversible before it ships. The project invariant "migrations must be reversible or back
up the SQLite file" is satisfied here by a real `downgrade()`; the pre-migration backup
lands in MVP phase 12.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Alembic env (already uses `build_engine()`) | `backend/alembic/env.py` |
| Empty baseline to chain from | `backend/alembic/versions/37d1f78a4d6e_baseline.py` (revision `37d1f78a4d6e`) |
| Model metadata | `from evertold.models import Base` |
| Health endpoint + page | `backend/src/evertold/api/health.py`, `frontend/src/lib/health.ts`, `frontend/src/lib/strings.ts`, `frontend/src/routes/+page.svelte` |
| Settings pattern (+ blank-env rule) | `backend/src/evertold/config.py` |
| Test fixtures to switch over | `backend/tests/conftest.py` (`_app_client`, phase-2 `db_session`) |

## Approach

One hand-written migration (autogenerate as a starting draft is fine, but the committed
file is reviewed and explicit) creating all 16 tables in FK-dependency order, seeding the
`rev_counter` row, then raw-SQL `entry_fts` + three triggers. Test fixtures move from
`create_all` to `alembic command.upgrade("head")` so model↔migration drift and the FTS
triggers are exercised by the whole suite. The dev seed (needed because session/link
creation is MVP phase 3) is a startup hook gated by `EVERTOLD_DEV_SEED`, default off, so
prod is unaffected.

## Implementation Steps

### Step 1 — `alembic/env.py`: wire metadata
**Model:** sonnet — two-line change, drift caught by the parity test.

In `backend/alembic/env.py`, replace `target_metadata = None` with:

```python
from evertold.models import Base
target_metadata = Base.metadata
```

Keep everything else exactly as-is (the `build_engine()` call is a plan-notes invariant).

### Step 2 — Migration `v1_schema`
**Model:** opus — the central schema artifact; FTS5/trigger SQL and reversibility are judgment-heavy.

Generate the scaffold with `cd backend; uv run alembic revision -m "v1 schema"` (chains to
`37d1f78a4d6e`), then write it fully by hand (or start from
`uv run alembic revision --autogenerate` output and review column-by-column against the
phase-01 plan). `upgrade()`:

1. `op.create_table(...)` in this order (FK targets first): `person`, `device_session`,
   `link_token`, `journal`, `audience`, `audience_member`, `grant`, `entry`, `entry_share`,
   `prompt`, `reservoir_prompt`, `life_fact`, `notification`, `email_job`, `sync_op`,
   `rev_counter` — every column/constraint/index exactly mirroring the models (String(36)
   ids, `sa.Enum(..., native_enum=False)` → VARCHAR + CHECK, the `entry_share_xor` and
   `rev_counter_singleton` check constraints, unique `token_hash` columns, the indexed
   FK/rev columns). `journal.default_audience_id` and `entry.answered_prompt_id` are plain
   `sa.String(36)` (no FK — matches models, comment why).
2. Seed the counter: `op.execute("INSERT INTO rev_counter (id, value) VALUES (1, 0)")`.
3. FTS5 (raw SQL via `op.execute`), external-content over `entry` (entry keeps its
   implicit rowid — it is not a WITHOUT ROWID table):

```sql
CREATE VIRTUAL TABLE entry_fts USING fts5(
    title, body,
    content='entry', content_rowid='rowid',
    tokenize='porter unicode61'
);
CREATE TRIGGER entry_fts_ai AFTER INSERT ON entry BEGIN
    INSERT INTO entry_fts(rowid, title, body) VALUES (new.rowid, new.title, new.body);
END;
CREATE TRIGGER entry_fts_ad AFTER DELETE ON entry BEGIN
    INSERT INTO entry_fts(entry_fts, rowid, title, body) VALUES ('delete', old.rowid, old.title, old.body);
END;
CREATE TRIGGER entry_fts_au AFTER UPDATE OF title, body ON entry BEGIN
    INSERT INTO entry_fts(entry_fts, rowid, title, body) VALUES ('delete', old.rowid, old.title, old.body);
    INSERT INTO entry_fts(rowid, title, body) VALUES (new.rowid, new.title, new.body);
END;
```

Soft-deleted (trashed) entries stay indexed on purpose — MVP phase 9's search query joins
`entry` and filters `deleted_at`/visibility there; the index only mirrors row content.

`downgrade()`: drop the three triggers, `DROP TABLE entry_fts`, then `op.drop_table` in
exact reverse creation order. Tokenizer note: `porter unicode61` matches ARCHITECTURE
§Search ("porter stemming").

### Step 3 — Switch test fixtures to migrations
**Model:** opus — touches the load-bearing `_app_client`/`db_session` fixtures; wrong ordering passes for the wrong reason.

In `backend/tests/conftest.py` add:

```python
def run_migrations() -> None:
    """Upgrade the current EVERTOLD_DATA_DIR database to head, exactly as prod boot does."""
    backend_dir = Path(__file__).resolve().parents[1]
    cfg = Config(backend_dir / "alembic.ini")
    cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    command.upgrade(cfg, "head")
```

(`from alembic import command; from alembic.config import Config`.) Call it in
`_app_client()` right after `get_settings.cache_clear()` / `db.reset_engine()` and before
`create_app()`; in the phase-2 `db_session` fixture replace `create_all` + the manual
`RevCounter` seeding with `run_migrations()` (delete the `_seed_rev_counter` helper).
Ordering matters: env vars must be set and caches cleared **before** `run_migrations()`,
because `alembic/env.py` reads `get_settings()`.

`backend/tests/test_models.py` keeps its private in-memory `create_all` engine (it tests
model shape, not the app path) — unchanged.

### Step 4 — `tests/test_migrations.py`
**Model:** sonnet — assertions fully specified.

Uses a `tmp_path` + monkeypatched `EVERTOLD_DATA_DIR` (same hygiene as `db_session`), and
the `run_migrations` helper plus `command.downgrade(cfg, "base")`.

| Test | Setup | Expected |
|---|---|---|
| `test_upgrade_creates_all_tables` | upgrade head on fresh db | inspector table names ⊇ the 16 tables + `entry_fts` present (query `sqlite_master` for name='entry_fts') |
| `test_rev_counter_seeded` | upgrade head | `SELECT value FROM rev_counter WHERE id = 1` → 0 |
| `test_migration_matches_metadata` | upgrade head; run `alembic.autogenerate.compare_metadata(MigrationContext.configure(conn), Base.metadata)` | diff list is empty (ignore the `entry_fts*` shadow tables and `alembic_version` by filtering names starting with `entry_fts`) — this is the model↔migration parity gate |
| `test_fts_triggers_track_insert_update_delete` | upgrade head; insert person/journal/entry via ORM session; update body; hard-DELETE the row via raw SQL | after insert: `SELECT count(*) FROM entry_fts WHERE entry_fts MATCH 'body-word'` = 1; after update to new text: old term 0 hits / new term 1 hit; after delete: 0 hits |
| `test_soft_deleted_entry_stays_indexed` | trash an entry via `soft_delete` + commit | FTS match still returns 1 row (search-time filtering is phase 9's job) |
| `test_downgrade_then_upgrade_round_trips` | upgrade head → downgrade base → upgrade head | no exception; tables present again; `rev_counter` reseeded |

### Step 5 — Dev seed + settings flags
**Model:** opus — auth-adjacent (creates a live session credential); flag-gating must fail safe.

`backend/src/evertold/config.py` — add fields (pattern-matching the existing ones):
`dev_seed: bool = False`, `dev_session_token: str = "dev-steward-token"`.

Create `backend/src/evertold/dev_seed.py`:

```python
def ensure_dev_fixture(session: Session) -> None:
    """Idempotently create the dev Steward + a device session for local development.

    Guarded by EVERTOLD_DEV_SEED; never runs in prod. Real session/link creation
    is MVP phase 3 — this exists so phase-2 API work is exercisable now.
    """
```

Behavior: look up a `DeviceSession` by `token_hash = hash_token(settings.dev_session_token)`
(import `hash_token` — created in plan phase 4; **for this phase inline the sha256
hexdigest here and leave a `TODO(phase-04): replace with auth.tokens.hash_token`** — or,
simpler and preferred: create `backend/src/evertold/auth/__init__.py` +
`backend/src/evertold/auth/tokens.py` with `hash_token(raw: str) -> str` (sha256 hexdigest)
**in this step**, and phase 4 reuses it). If the session row exists → return. Otherwise
create `Person(display_name="Dev Steward", is_steward=True)` and
`DeviceSession(person_id=..., token_hash=hash_token(...), label="dev fixture")`, commit.

Wire into `create_app()` (`backend/src/evertold/main.py`) via a FastAPI lifespan handler
(the app currently has none — add `@asynccontextmanager async def _lifespan(app)` passed
as `FastAPI(lifespan=...)`): if `get_settings().dev_seed`, open a session via the same
factory path `get_session` uses and call `ensure_dev_fixture`. Log loudly:
`logger.warning("EVERTOLD_DEV_SEED is on — dev Steward session active")`.

Update `.env.example`: add (comment on the line **above** each key, never inline —
user-global dotenv rule):

```
# Dev only: seed a Steward + device session at boot. Never enable in production.
EVERTOLD_DEV_SEED=0
# Cookie value for the seeded dev session (only read when EVERTOLD_DEV_SEED=1).
EVERTOLD_DEV_SESSION_TOKEN=dev-steward-token
```

Tests (append to `backend/tests/test_migrations.py` or a small `test_dev_seed.py` —
prefer the latter): seed-on flag creates person+session once and is idempotent across two
startups; flag-off (default `client` fixture) creates nothing.

### Step 6 — Health page schema revision
**Model:** sonnet — mirrors an existing pattern end to end.

Backend (`backend/src/evertold/api/health.py`): add
`schema_revision: str | None` to `DatabaseHealth`; populate via
`session.execute(text("SELECT version_num FROM alembic_version")).scalar_one_or_none()`
wrapped in a `try/except OperationalError` → `None` (an unmigrated db is a health signal,
not a crash — matches the "loud but structured" existing behavior).

Frontend: `frontend/src/lib/health.ts` — add `schema_revision: string | null` to
`DatabaseHealth`; extend `describeHealth` so the detail line appends the revision when
present (new string in `frontend/src/lib/strings.ts`, e.g.
`health.schemaRevision(rev: string)` — all copy through `strings.ts`, project rule).
Update `frontend/src/lib/health.test.ts` cases for both `schema_revision` present and
`null`. `+page.svelte` needs no change if it renders `detail` (verify; it does per the
describeHealth pattern).

Backend test: extend `backend/tests/test_health.py` — migrated `client` fixture now
returns a non-null `schema_revision` equal to the head revision id.

## Tests

Tables in Steps 4–6: `test_migrations.py` (6), `test_dev_seed.py` (2–3), health extensions
(backend + Vitest). Entire earlier suite green on the migration-based fixtures.

## Verification

```powershell
cd backend; uv run pytest -q                     # all green, 0 warnings
cd backend; uv run ruff check src tests; uv run ruff format --check src tests
just test-web                                    # Vitest incl. updated health cases
just migrate                                     # applies cleanly to backend/data
cd backend; uv run alembic downgrade base; uv run alembic upgrade head   # reversibility, scratch data dir
```

Manual smoke: `EVERTOLD_DEV_SEED=1 just dev-api` → `GET /api/health` shows
`"schema_revision"`; boot log carries the dev-seed warning.
