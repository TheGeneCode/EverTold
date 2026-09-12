# Notes for future plans

- **A sync/mirror write function that takes a whole row (not just an id) must have its caller
  snapshot that row with `$state.snapshot()` before passing it in, whenever the row could have
  come from a Svelte `$state` array/object.** `sync/prompts.ts::setAskWithdrawn` takes the row
  rather than an id by design (a pull may already have tombstoned it out of the mirror before
  Undo is tapped), and its first caller passed `item.prompt` straight from the page's `$state`
  `asked` array into a Dexie `.put()`. Dexie/IndexedDB structured-clones the record, and a
  Svelte 5 `$state` proxy is not cloneable — this throws `DataCloneError`, silently in
  production (an unhandled rejection) but caught immediately by a Vitest component test backed
  by fake-indexeddb. Fixed at both call sites (`+page.svelte`'s `remove`/`undoRemove`) with
  `$state.snapshot(prompt)`. Any future write function with the same "takes a row, not an id"
  shape should snapshot at the call site, not assume the caller will remember to.
  (ask-edit-withdraw-phase-02.md)
- **A Playwright locator built with `.filter({ hasText })` is live, not a one-time snapshot** —
  it re-evaluates on every retry, so once the matched element's text changes away from that
  filter (a reword, a status change), the locator stops matching and a later assertion against
  it fails with "element(s) not found," not a content mismatch. Get a fresh locator (filtered by
  the *new* expected text) for any assertion made after the content changes, rather than reusing
  the original filtered locator across the change. (ask-edit-withdraw-phase-02.md)
- **A plan touching `scripts/`, `ops/`, `docker-compose*.yml` or deploy config must name
  `just test-api-ops` in its `## Verification` block, in addition to `just check-fast`.**
  `backend/pyproject.toml` now registers an `ops` pytest marker (scope, not cost) on the four
  modules that shell out to bash/PowerShell/docker compose to verify those artefacts;
  `test-api-fast` (check-fast's backend leg) deselects them, so a break there is invisible to
  the fast tier and only caught by CI's unfiltered `test-api` — one push cycle late. Run the
  set directly, serially, with `just test-api-ops` (~105s, 144 tests) rather than adding those
  files to a hand-picked `uv run pytest` list. There is also a `slow` marker — a cost label
  only, never deselected by any tier — for re-auditing the durations tail:
  `cd backend && uv run pytest -m slow --durations=0`. Both markers are enforced by
  `backend/tests/test_pytest_markers.py` (classification drift guard) and
  `backend/tests/test_ci_workflow.py`'s `# --- Marker-slicing guards ---` section (recipe-flag
  drift guard) — a new subprocess-heavy test module that isn't marked `ops` or exempted in
  `_NOT_OPS_BY_DESIGN` fails loudly at collection time. (add-pytest-markers-suite-slicing.md,
  `docs/TEST-PERFORMANCE.md` §T4)
- **Two independent `alembic upgrade head` runs in the same process can emit different
  `CREATE TABLE` SQL text for the same table** — FOREIGN KEY/UNIQUE constraint clauses on
  multi-constraint tables (`link_token`, `prompt`, `device_session` in this schema) come out
  in a different order each time, confirmed with two bare `upgrade_to_head()` calls and no
  copying involved. A test comparing schemas via raw `sqlite_master.sql` text (rather than via
  `alembic.autogenerate.compare_metadata`, which normalizes this) must sort each `CREATE
  TABLE`'s top-level comma-separated clauses before comparing — see
  `backend/tests/test_schema_template.py::_normalize_table_sql`. Index/trigger/view SQL was not
  observed to have this problem. (replace-per-test-alembic-replay.md)
- **`backend/tests/conftest.py::provision_schema()` is now how a fixture gets a
  head-schema SQLite file without paying for a migration replay** (`shutil.copy2` from a
  session-scoped template keyed on the head revision + a digest of every `alembic/versions/*.py`
  file). Only `run_migrations()` (raw `upgrade_to_head()`) still exercises real Alembic — reserve
  it for tests that assert on migration *behavior* (round-trips, backfills, `alembic_version`
  after a specific step), not merely needing a schema. A future fixture that needs a migrated
  database should call `provision_schema()`, not add a third way to build one.
  (replace-per-test-alembic-replay.md)
- **A schema-identity test must not compare a `db_session`-opened database against a bare
  `run_migrations()`/`provision_schema()` one.** Opening a real app session runs
  `db.py::_set_sqlite_pragmas`'s `PRAGMA optimize=0x10002` on connect, which can populate
  `sqlite_stat1` as a side effect of *using* the database — unrelated to how its schema was
  built. Compare two databases that were never opened through a live app session, or the
  asymmetry shows up as a spurious extra-table diff. (replace-per-test-alembic-replay.md)
- **A domain module that must read attributes off an object validated by `api/schemas` (a
  Pydantic model) without importing it should define a leaf `Protocol` module under its own
  package, not import the Pydantic model directly.** `sync/ops.py::OpEnvelope` is the pattern:
  it imports nothing from `evertold`, `api/schemas/sync.py::SyncOpIn` satisfies it structurally,
  and `sync/service.py` types against the Protocol. This preserves the pre-existing invariant
  that no module outside `evertold/api/` imports `evertold.api.*` (verified by
  `grep -rn "from evertold.api" backend/src/evertold/<domain>/`). Protocol members must be
  read-only `@property`, never bare attribute annotations — bare attributes are invariant in
  structural typing and reject an implementer whose field types are merely narrower (e.g. extra
  `min_length`/`max_length` constraints); read-only properties are covariant. A container
  parameter typed against the Protocol (e.g. `Sequence[OpEnvelope]`) must use `Sequence`, not
  `list` — `list` is invariant, so a caller's concrete `list[SyncOpIn]` would not satisfy
  `list[OpEnvelope]`. Since this backend has no static type checker, pin the conformance with a
  runtime test pair: `isinstance(concrete_instance, TheProtocol)` plus
  `get_protocol_members(TheProtocol) == set(ConcreteModel.model_fields)` (the second catches
  drift a lone `isinstance` check would miss — `runtime_checkable` only checks attribute names
  exist, not types). (replace-op-any-sync-envelope.md)
- **`demo_seed/bulk.py::bulk_entry_fields(count)` is now the one place the deterministic filler
  corpus (`BULK_SEED = 1979`, the subjects/places/objects word lists) is generated.** A future
  plan that needs bulk-ish text for seeding or a perf test should call this rather than writing a
  second generator — `seed_bulk_for_journal` (the demo-seed CLI path) and
  `backend/tests/test_large_journal_perf.py` (the perf-budget seeder) already share it, and a
  second generator would drift from both. Each row's RNG draws depend only on its own index, not
  on the total `count` requested, so `bulk_entry_fields(N)[:k] == bulk_entry_fields(k)` for any
  `k <= N` — a future caller can rely on this prefix-independence. (large-journal-scaling phase 4)
- **A test module's own `logger.info(...)` calls do not appear under plain `pytest -s`, or even
  `--log-cli-level=INFO`, unless the test also goes through `evertold.main.create_app()`
  (the `client`/`spa_client`/`app_db` fixtures).** `logging_config.py::configure_logging` is what
  attaches handlers and sets levels, and it only runs at app startup; a test using the bare
  `db_session` fixture never triggers it, so the root logger stays at its Python default
  (WARNING) and `logger.info` calls are dropped before any handler sees them — this is not a
  pytest capture setting, it's the message never being emitted. To assert on log content from a
  `db_session`-only test, use `caplog.at_level(...)` (see `test_import_plan.py`,
  `test_logging_redaction.py`) rather than `-s`. To *read* the figures a perf-style test logs
  (for a summary write-up, say), a throwaway probe test that `print()`s instead of `logger.info`s
  is the reliable way, not `-s`. (large-journal-scaling phase 4)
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
- **`evertold.datadir_file.DataDirFile` is now the one way to persist a small string as its
  own file on the data volume, minted lazily on first read.** `instance.py` (the install id)
  and `mail/secret.py` (the unsubscribe HMAC key) both delegate to it — a future plan needing
  another data-volume-backed value (another instance-scoped secret, a feature flag file, etc.)
  should instantiate `DataDirFile(filename, max_len=..., label=...)` rather than re-implementing
  the double-checked lock / write-then-replace / corrupted-file-recovery dance a third time.
  Each caller needs its own `DataDirFile` instance (own lock, own filename) — do not share one
  instance across two different values.
- **A token that must be stored hashed but also re-emitted unchanged in a later message
  (an unsubscribe-style link) cannot be random — it must be *derived*.** `mail/prefs.py::
  derive_unsubscribe_token` is `HMAC-SHA256(<data-volume secret>, <stable id>)`: reproducible
  forever from the id alone, so hashing the output for storage loses nothing. A future plan
  adding a similar "resend the same link weeks later, but never store it in the clear" token
  should reuse this shape (a `DataDirFile`-backed HMAC key + a pure derivation function) rather
  than reintroducing a plaintext or one-shot-random column. (backend-hardening-log-hygiene-
  batch-phase-02.md)
- **A plan's `## Verification` block names a justfile tier, not a hand-rolled command line:
  `just check-fast` for lint + unit tests on both stacks, `just check-e2e-smoke <specs>` for
  the Playwright specs the change can break, and narrow `uv run pytest tests/test_x.py` only
  for a file those tiers do not reach.** `just check-full` (and `just test-e2e`, and
  `just test-matrix` on a slow day) cannot complete inside the 600s cap `implement_guard.py`
  imposes on a synchronous Bash call while a plan checkpoint is in flight — an agent that tries
  burns ten minutes and gets a timeout instead of a result. Before this split every completed
  plan re-decided its own scope, which is why no two `## Verification` blocks under
  `plans/complete/` agree. (`docs/TEST-PERFORMANCE.md` §T2)
