# Notes for future plans

- **`api/schemas` is a package now, not a module — a new Pydantic schema must be added to the
  right domain module *and* re-exported from `api/schemas/__init__.py` (import line + `__all__`
  entry), or `backend/tests/test_schemas_package.py` fails the build.** Import sites are
  unchanged and must stay that way: always `from evertold.api.schemas import Foo`, never from a
  domain module. Three rules the guard suite enforces: the cross-module import graph must stay
  acyclic (`auth`/`admin` -> `common`; `sync` -> `entries`/`facts`/`prompts`/`reactions`;
  everything else a leaf, verified by AST *and* by a fresh-interpreter standalone import), a
  validator needed by two or more domains belongs in `common.py` rather than being duplicated or
  cross-imported, and `SyncAction`-style `Literal` aliases have `__module__ == "typing"` so only
  `test_all_entries_resolve` catches them. There is deliberately no `export.py` — the archive
  endpoint streams a `FileResponse` and puts nothing on the wire as JSON. Schemas stay
  wire-only: import a domain service under `if TYPE_CHECKING` only, never at runtime.
  (plans/22 - schemas-package-split/)
- **CI now runs `just` recipes only — a new/renamed justfile recipe that CI should run must
  be added to `.github/workflows/ci.yml` or `e2e.yml` explicitly, and any new `check`-style
  npm/uv/pytest/playwright command inside a workflow's `run:` line is rejected by
  `backend/tests/test_ci_workflow.py`.** That guard text-scans both workflow files (no YAML
  parser dependency) for eight forbidden raw-command substrings (`uv run pytest`, `npm run
  build`, `npx playwright test`, etc.) and asserts every `just <name>` invocation resolves to
  a real justfile recipe. A plan adding a new check step to CI should call it through `just`,
  not the raw tool. (plans/21 - github-actions-ci/)
- **A test requesting `db.session_scope()` (directly, or transitively via code under test
  like a scheduler job wrapper) must also request the `db_session` fixture, even if it never
  touches the session `db_session` yields.** `db_session` is what points `db.get_engine()`'s
  module-level singleton at an isolated tmp-dir database; without it, a job wrapper's own
  internal `session_scope()` call silently falls back to whatever engine is already live in
  the process — which, if no earlier test has built one yet, is `Settings().data_dir`'s
  relative default (`Path("data")`), i.e. a developer's real `backend/data/evertold.db` on
  disk. Confirmed by a test that opened a live WAL connection against that file before the
  fixture was added (sqlite-pragma-tuning-phase-02.md, `test_optimize_job_swallows_a_crashing_tick`).
  This applies beyond that one test: any future scheduler-job-wrapper test needs the same
  isolation fixture requested up front, not just when the test appears to need a session.
- **`PRAGMA optimize` gotcha for future maintenance-tick tests:** a freshly migrated, never-
  seeded SQLite database is not "empty" from `PRAGMA optimize`'s point of view — bookkeeping
  tables (`alembic_version`, sync's `rev_counter`, FTS5 shadow tables) already exist and get
  analyzed, so `sqlite_stat1` is non-empty even before any domain row is inserted. Don't
  assert `sqlite_stat1` is empty on a fresh DB as a baseline; assert it grows after seeding
  instead (sqlite-pragma-tuning-phase-02.md).
- **Batch-mode `op.batch_alter_table` on any self-referencing or FK-parent table needs no
  `PRAGMA foreign_keys` bracket of its own.** `backend/alembic/env.py::run_migrations_online`
  disables FK enforcement for the whole migration run and re-enables it after a post-run
  `PRAGMA foreign_key_check` (`_assert_no_fk_violations`, raises on any orphan). Do **not**
  add a per-migration `bind.execute(sa.text("PRAGMA foreign_keys=OFF/ON"))` bracket — an
  inner `finally: ... ON` would re-enable enforcement mid-run for every migration that
  follows it in the same invocation and silently defeat the global guard. (BACKLOG #8,
  closed 2026-08-25.)
- **`alembic upgrade head --sql` (offline script generation) does not work for the full
  migration chain.** `819bec268b5c_add_prompt_reservoir_prompt_id.py` is the first of several
  migrations to call `batch_alter_table` without `copy_from`, and Alembic's offline mode
  requires a live connection to reflect the table for batch mode — it raises
  `alembic.util.exc.CommandError`. Pre-existing, not introduced by the FK-guard fix, but
  discovered while adding its offline-mode test coverage. If a future plan needs offline SQL
  generation to work end-to-end (e.g. ops tooling that pre-renders migration scripts), this
  will need fixing first — it's currently only exercised for slices of the chain that predate
  the first batch migration.
