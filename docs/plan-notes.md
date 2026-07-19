# Notes for future plans

Decisions and constraints established while implementing earlier phases. Terse by design:
one bullet per rule, with the reason. Later plans must respect these.

## From walking-skeleton phase 1 (backend skeleton)

- **Never build a SQLAlchemy engine outside `evertold.db.build_engine()`.** WAL, `foreign_keys=ON`,
  and `busy_timeout` are enforced only by the `connect` event listener that `build_engine()`
  attaches. A hand-rolled `create_engine` silently falls back to `journal_mode=delete`.
- **`alembic/env.py` calls `build_engine()`, not `engine_from_config`** (a deliberate deviation
  from the phase-1 plan text). Migrations therefore get the same pragmas and auto-create the
  data dir. `sqlalchemy.url` in `alembic.ini` is intentionally blank; env.py sets it from
  `get_settings().database_url` for offline mode.
- **Pragma order matters:** `busy_timeout` must be set *before* `journal_mode=WAL`. Converting a
  cold database to WAL takes a brief exclusive lock, and a connection with no busy handler yet
  raises `database is locked` instead of waiting. Found by concurrency tests, not review.
- **`get_engine()` is double-checked-locked** and `build_engine()` opens a throwaway warm-up
  connection so the WAL conversion happens exactly once. Do not "simplify" either away.
- **Tests that change `EVERTOLD_*` env must call `get_settings.cache_clear()` and
  `db.reset_engine()`** — `get_settings` is `lru_cache`d, so stale settings reuse the previous
  temp dir's engine and pass for the wrong reason. Reuse the `client` fixture in
  `backend/tests/conftest.py` rather than re-rolling it.
- **Dev dependency is `httpx2`, not `httpx`.** Starlette 1.3.1 emits a deprecation warning with
  httpx, and the project requires a 0-warning test run.
- **`EVERTOLD_DATA_DIR` is relative by default** (`data/`), resolving against the working
  directory — `backend/data` under `just dev-api`, `/data` in the container.
- **`tests/test_health.py::test_unknown_api_path_is_404` and
  `test_root_path_is_404_before_spa_fallback_exists` are phase-3 guards.** When the SPA catch-all
  route lands, `/api/*` misses must still return JSON 404s; only the root-path test should change.
- **`justfile` is append-only across phases.** Phases 2–4 add frontend/docker recipes and extend
  the `check` recipe; keep it as the single entry point for every command in the README.
- Health failures are currently loud (a bad `EVERTOLD_DATA_DIR` raises rather than degrading to
  `status: "degraded"`). If graceful degradation is ever wanted, that is a deliberate change to
  `api/health.py`, and the two error-path tests encode today's behaviour.
