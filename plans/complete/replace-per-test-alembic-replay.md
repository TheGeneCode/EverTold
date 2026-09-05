# Plan: Replace per-test Alembic replay with a copied session template database

## Context

`backend/tests/conftest.py::run_migrations()` calls `upgrade_to_head()` on every test that
requests `client`, `db_session`, `spa_client`, `instance`, `app_db` or `blob_root` — 2014 of
2946 backend test functions. Measured 2026-09-05: 193 ms per call, 88% of the ~220 ms fixture
setup, ~6.5 minutes of the 18m08s serial run, and the cost is `tests x migrations`, so each of
the ~2 migrations added per week permanently adds ~20s to the serial suite. This is issue
**T1** in `docs/TEST-PERFORMANCE.md`. The fix is to migrate once per pytest run into a template
SQLite file and `shutil.copy2` it into each test's `EVERTOLD_DATA_DIR` — measured 1.31 ms
against 193 ms, and flat as migrations accumulate.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| The file this plan rewrites | `backend/tests/conftest.py` |
| Real Alembic replay (unchanged, still used) | `evertold.migrations.upgrade_to_head` |
| Alembic `Config` rooted at `backend/` | `evertold.migrations.alembic_config` |
| Head revision lookup | `alembic.script.ScriptDirectory.from_config(cfg).get_current_head()` |
| Database path (single source of truth) | `evertold.config.Settings.database_url` -> `sqlite:///{data_dir}/evertold.db` |
| Engine reset / settings cache | `evertold.db.reset_engine`, `evertold.config.get_settings.cache_clear` |
| xdist shared-root recipe | `tmp_path_factory.getbasetemp()`, env `PYTEST_XDIST_WORKER` |
| Cross-process lock | `filelock.FileLock` (installed transitively today; Step 1 makes it explicit) |
| Domain factories for the new tests | `backend/tests/factories.py` — `make_person`, `make_journal`, `make_entry` |
| Prior art for a schema-identity assertion | `backend/tests/test_migrations.py::test_migration_matches_metadata` |
| Prior art for data-dir isolation assertions | `backend/tests/test_migrations.py::test_run_migrations_isolates_sequential_data_dirs` |
| Issue being closed + measurement baseline table | `docs/TEST-PERFORMANCE.md` §T1, §"Measurement baseline" |

### Facts verified during exploration — do not re-derive

- After `upgrade_to_head()` returns, the data dir contains **only** `evertold.db`. No `-wal`,
  no `-shm`: `alembic/env.py::run_migrations_online` disposes its engine in a `finally`, the
  last connection closes, and SQLite checkpoints and removes the sidecars. Copying the single
  file is therefore complete. The plan still asserts this rather than assuming it.
- The file is 319,488 bytes at head `89987affba45`; `journal_mode` is persisted as `wal` in the
  header, so a copy is already a WAL database exactly like a freshly migrated one.
- The template contains **no** `sqlite_stat1` table (`PRAGMA optimize=0x10002` on an empty
  database writes nothing), so
  `test_db_optimize.py::test_run_optimize_tick_on_freshly_migrated_empty_database_still_analyzes_bookkeeping`
  sees exactly the state it sees today. This was the one assertion in the suite that could
  plausibly have been coupled to how the schema was built; it is not.
- `shutil.copy2` of that file measured **1.28 ms** on this box.
- **`_app_client()` is imported and called with no arguments** by `test_spa_serving.py`,
  `test_main_scheduler.py`, `test_dev_seed_api.py`, `test_dev_mailbox_api.py` and
  `test_dev_run_jobs_api.py` — ~34 call sites. Its signature must not change, so the template
  path must reach it through module state, not a fixture argument.
- `run_migrations` is imported from `conftest` and called **directly inside test bodies** by
  `test_migrations.py`, `test_ops_migrate.py`, `test_health.py`, `test_auth.py`,
  `test_dev_seed.py`, `test_import_apply.py`, `test_import_plan.py`, `test_import_roundtrip.py`.
  None of those calls go through a fixture, so leaving `run_migrations()` semantically
  untouched keeps every one of them on the real Alembic path with zero edits.

### Migration-behaviour audit (the prompt's "audit the other fixture users")

Every module that touches Alembic was read. Result: **no fixture user needs to stay on the real
path.**

| Module | Uses | Verdict |
|---|---|---|
| `test_migrations.py` | its own `migrated_engine` fixture calls `run_migrations()`; ~40 tests call `command.upgrade`/`command.downgrade` | **Unchanged.** It does not use a conftest fixture at all, so it keeps the real replay for free. |
| `test_ops_migrate.py` | its own `data_dir`/`migrated_data_dir` fixtures call `run_migrations()` | **Unchanged**, same reason. |
| `test_health.py`, `test_auth.py`, `test_dev_seed.py`, `test_import_{apply,plan,roundtrip}.py` | `run_migrations()` in the test body | **Unchanged.** `test_health.py::test_health_reports_applied_schema_revision` uses the `client` fixture and reads `alembic_version`; a copied template is stamped at head, so it still passes. |
| `test_checkpoint_store.py`, `test_checkpoint_meta.py` | `instance` fixture, plus `command.downgrade(..., "-1")` and `upgrade_to_head()` **in the test body** | **Moves to the template.** These assert on checkpoint save/restore behaviour, not on how the schema was built. They downgrade and re-upgrade a database whose `alembic_version` is at head — byte-identical starting point either way. |
| `test_db_optimize.py` | `db_session` | **Moves to the template.** See the `sqlite_stat1` finding above. |
| `test_demo_seed.py`, `test_demo_seed_content.py` | `upgrade_to_head()` in the test body | **Unchanged.** |
| `test_search_maintenance.py`, `test_ci_workflow.py` | mention Alembic only in comments / path strings | **Unchanged.** |

## Approach

Add a session-scoped, `autouse` fixture `_schema_template` that migrates one throwaway database
to head and publishes it at `<per-run tmp root>/schema-<fingerprint>.db`, then stores that path
in a module global. A new `provision_schema()` copies it into the caller's `EVERTOLD_DATA_DIR`;
`_app_client()`, `db_session` and `instance` call it instead of migrating. `run_migrations()`
keeps its exact current behaviour and its exact signature, so the eight modules that import it
and the ~34 zero-arg `_app_client()` call sites need no edit — **`conftest.py` is the only
existing source file that changes.**

Two deliberate strengthenings over the literal brief. First, the template filename is keyed on
the head revision **and** a SHA-256 digest of every file in `alembic/versions/`. Head alone
answers "a migration was added"; the digest also answers "a migration was edited in place",
which this repo does routinely — `justfile::lint-api` lints `alembic` for exactly that reason.
A stale template is the only silent failure mode of this design, so the key is deliberately
stronger than asked. Second, the shared root is the **per-run** basetemp, not
`getbasetemp().parent` in serial mode: under xdist `.parent` is the run's numbered directory
(correct), but in a serial run `getbasetemp()` *is* that directory and `.parent` is
`pytest-of-<user>/`, which pytest never prunes — a template dropped there would outlive the run
and accumulate one file per fingerprint forever.

Rejected: a `session`-scoped fixture handing the path down as a fixture argument (would force a
signature change on `_app_client()` and 34 call sites); an `O_EXCL` spin-lock (`filelock` is the
documented pytest-xdist recipe and is already installed); caching the template across runs in a
user-level cache directory (buys 193 ms once per run and reintroduces the staleness risk this
design exists to eliminate).

## Implementation Steps

**Model profile:** 1 opus · 5 sonnet · 0 haiku

### Step 1 — Make `filelock` an explicit dev dependency

**Model:** sonnet — one-line dependency edit plus a lock refresh.

`filelock` 3.32.2 is present in `backend/.venv` today, but only transitively via
`pip-audit -> cachecontrol[filecache]`. The test suite must not depend on an audit tool's
transitive graph.

In `C:\Users\localuser\dev\evertold\backend\pyproject.toml`, add `"filelock>=3.13",` to the
`[dependency-groups] dev` list, keeping the existing ordering style (append after
`"pip-audit>=2.7",`):

```toml
[dependency-groups]
dev = [
    "pytest>=8.4",
    "pytest-xdist>=3.6",
    "ruff>=0.12",
    "hypothesis>=6.100",
    "httpx2>=2.7.0",
    "pip-audit>=2.7",
    "filelock>=3.13",
]
```

Then, from `C:\Users\localuser\dev\evertold\backend`, run `uv sync` and commit the resulting
`uv.lock` change alongside it.

### Step 2 — Capture the BEFORE timings

**Model:** sonnet — measurement only, no edits. Must run before Step 3.

Run both, from `C:\Users\localuser\dev\evertold\backend`, and record the wall-clock figures
verbatim into the scratchpad for Step 6:

```
time uv run pytest -q tests/test_entries_api.py tests/test_search_api.py tests/test_sync_api.py tests/test_export_api.py tests/test_admin_api.py tests/test_facts_api.py tests/test_prompt_api.py tests/test_viewer_read_api.py
```

```
cd C:\Users\localuser\dev\evertold && time just test-api
```

**Why a subset for the serial number, stated rather than fudged.** The prompt asks for
before/after on `uv run pytest -q`. That command is the *serial* suite: 18m08s before and a
projected ~11.5m after, and `~/.claude/hooks/implement_guard.py` denies backgrounding while an
`/implement-plan` checkpoint is in flight, with a hard 600s cap on a synchronous Bash call. So
the whole-suite serial run cannot be measured from inside this plan in either state. The eight
modules above are a fixed, heavily fixture-backed slice — 315 tests — and were already measured
serially at **130.83 s (2m13s)** on this box on 2026-09-05 against the current tree, which is
the BEFORE number to reuse if the re-run agrees within noise. Expected AFTER: 315 x 193 ms
saved is ~61 s, so roughly **70 s**. `just test-api` (`-x -q -n auto`, 3m24s baseline) fits
inside the ceiling and is measured in full, before and after. Step 6 reports both pairs and
prints the exact whole-suite command for a human to run outside the plan:
`cd backend && uv run pytest -q`.

### Step 3 — Rewrite `backend/tests/conftest.py`

**Model:** opus — module-level mutable state shared across xdist workers, a cross-process lock,
and settings-cache/engine lifetime ordering during session setup. The known silent-failure
invariant here is leaking `get_settings`'s `lru_cache` or `db._engine` out of the template
build into the first test.

This step is self-contained. Everything it needs is stated below.

**File:** `C:\Users\localuser\dev\evertold\backend\tests\conftest.py` (187 lines today).

**Invariants that must survive this edit:**

- `run_migrations()` keeps its name, its zero-argument signature and its exact behaviour
  (`upgrade_to_head()`). Eight test modules import it from `conftest` and call it in test
  bodies; `test_migrations.py` builds its own `migrated_engine` fixture on it.
- `_app_client()` keeps its zero-argument signature. Five modules import it and call it
  `with _app_client() as test_client:` across ~34 sites.
- `SPA_SHELL`, `SPA_ASSET` and `build_fake_spa` keep their names (`test_spa_serving.py` imports
  the first two).
- No test's assertions change. No other file in `backend/tests/` is edited by this step.
- The four `autouse` function-scoped fixtures (`_reset_rate_limiter`,
  `_disable_cadence_scheduler`, `_disable_email_worker`, `_disable_db_optimize_job`) and the
  `mailbox` fixture are untouched.

**3a. Imports.** The module currently imports:

```python
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from evertold import db
from evertold.auth.ratelimit import limiter
from evertold.config import get_settings
from evertold.migrations import upgrade_to_head
```

Add `hashlib`, `os` and `shutil` to the stdlib block; `from alembic.script import
ScriptDirectory` and `from filelock import FileLock` to the third-party block; and widen the
migrations import to `from evertold.migrations import alembic_config, upgrade_to_head`.

Note on import ordering, so nobody "fixes" it back: `alembic.script` belongs in the
**third-party** block even though `backend/alembic/` is a local directory — ruff's isort
resolves the submodule, and `backend/alembic/script/` does not exist. This matches
`test_ops_migrate.py:10`. Do not hand-tune any of this; run `just fix-api` (CLAUDE.md: lint
auto-fixes are the formatter's job).

**3b. Insert the template machinery** immediately above the existing `run_migrations()`
definition:

```python
_TEMPLATE_DB: Path | None = None
"""The session's pre-migrated SQLite file, set by `_schema_template`, read by
`provision_schema`.

A module global rather than a fixture argument because `_app_client()` is a plain context
manager that test_spa_serving.py, test_main_scheduler.py, test_dev_seed_api.py,
test_dev_mailbox_api.py and test_dev_run_jobs_api.py import and call with no arguments across
~34 sites. Threading a path through would mean editing all of them for no gain."""


def _versions_digest(versions_dir: Path) -> str:
    """SHA-256 over every migration script in `versions_dir`, name and bytes, sorted."""
    digest = hashlib.sha256()
    for path in sorted(versions_dir.glob("*.py")):
        digest.update(path.name.encode("utf-8"))
        digest.update(path.read_bytes())
    return digest.hexdigest()


def _schema_fingerprint() -> str:
    """Identity of the schema a template must contain: head revision + migration digest.

    The head revision alone answers "was a migration added". The digest also answers "was a
    migration edited in place", which this repo does routinely -- `justfile::lint-api` puts
    `alembic` in scope precisely because migrations are hand-edited after autogenerate, and one
    had already slipped through when the scope was `src tests` alone. A stale template is the
    single silent failure mode of copying instead of migrating, so the key is deliberately
    stronger than the head revision by itself.
    """
    cfg = alembic_config()
    head = ScriptDirectory.from_config(cfg).get_current_head()
    versions = Path(cfg.get_main_option("script_location")) / "versions"
    return f"{head}-{_versions_digest(versions)[:12]}"


def _build_template(target: Path, scratch: Path) -> None:
    """Migrate a throwaway data dir to head and publish the result at `target`.

    Runs inside its own `MonkeyPatch` context and restores the settings cache and the engine
    afterwards. This executes during *session* setup, when no test's own `monkeypatch.setenv`
    is in force, so leaking either one would hand the first test a live connection to this
    scratch database instead of its own.
    """
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("EVERTOLD_DATA_DIR", str(scratch))
        get_settings.cache_clear()
        db.reset_engine()
        try:
            upgrade_to_head()
        finally:
            db.reset_engine()
    get_settings.cache_clear()

    # `alembic/env.py::run_migrations_online` disposes its engine in a `finally`, so the last
    # connection is already closed and SQLite has checkpointed and deleted the sidecars.
    # Asserted rather than assumed: a template published beside a live WAL would be copied
    # without it and would silently lose the tail of the migration run.
    for sidecar in ("evertold.db-wal", "evertold.db-shm"):
        assert not (scratch / sidecar).exists(), f"template was built with a live {sidecar}"

    # Publish atomically. Readers take no lock of their own -- the filename is content-keyed,
    # so the only thing that must hold is that `target` is never observable half-written.
    os.replace(scratch / "evertold.db", target)


@pytest.fixture(scope="session", autouse=True)
def _schema_template(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    """Migrate once per pytest run; every test copies the result.

    `just test-api` runs `-n auto` (16 workers on this box), so exactly one worker may build:
    the rest block on the lock and reuse what it published.
    """
    global _TEMPLATE_DB
    base = tmp_path_factory.getbasetemp()
    # Under xdist each worker's basetemp is `<run>/popen-gwN`, so `.parent` is the one
    # directory they share for this run. In a serial run `getbasetemp()` is already that
    # per-run directory and `.parent` would be `pytest-of-<user>/`, which pytest never prunes
    # -- a template dropped there would outlive the run and accumulate one file per
    # fingerprint forever.
    root = base.parent if os.environ.get("PYTEST_XDIST_WORKER") else base
    target = root / f"schema-{_schema_fingerprint()}.db"
    with FileLock(f"{target}.lock"):
        if not target.exists():
            _build_template(target, tmp_path_factory.mktemp("schema-build"))
    _TEMPLATE_DB = target
    yield target
    _TEMPLATE_DB = None


def provision_schema() -> None:
    """Install the head schema into the current EVERTOLD_DATA_DIR by copying the template.

    What every fixture in this file calls instead of migrating. Measured on the dev box:
    1.31 ms against `upgrade_to_head()`'s 193 ms, and -- unlike the replay -- flat as
    migrations accumulate rather than growing ~10 ms per migration per test.

    Caller must have set EVERTOLD_DATA_DIR and called `get_settings.cache_clear()` first,
    exactly as `run_migrations()` requires.

    What this trades away, written down rather than dropped. The rationale this replaces was
    "tests build their schema the same way `scripts/entrypoint.sh` does rather than via
    `create_all`, which catches model<->migration drift". That guarantee is not weakened, it
    just stops being paid for 2014 times: drift is a property of the schema, not of each test,
    and `test_migrations.py::test_migration_matches_metadata` already asserts it once against a
    database built by the real `upgrade_to_head()`. Every test still gets the FTS5 table and
    triggers, because the template is built by that same function -- raw SQL `create_all`
    cannot produce, carried in the copied file. Where "every test builds its schema the way
    production does" was true before, "one test does" is true now, and that one test is the one
    that was ever actually asserting it.

    The genuinely new failure mode is a *stale* template -- a schema built before a migration
    was added or edited -- which is why `_schema_fingerprint()` keys the file on the head
    revision and a digest of every migration script, and why it lives in the per-run tmp root
    instead of a cache that survives the run.
    """
    if _TEMPLATE_DB is None:  # pragma: no cover - the autouse session fixture always sets it
        raise RuntimeError(
            "provision_schema() called before the `_schema_template` session fixture ran"
        )
    database = Path(get_settings().database_url.removeprefix("sqlite:///"))
    database.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(_TEMPLATE_DB, database)
```

`database_url` is `f"sqlite:///{self.data_dir / 'evertold.db'}"`
(`backend/src/evertold/config.py:285-286`), so `removeprefix` recovers exactly the path
`alembic/env.py` hands SQLAlchemy — one source of truth for the filename rather than a second
literal `"evertold.db"` in the test tree.

**3c. Rewrite `run_migrations()`'s docstring**, keeping the body as `upgrade_to_head()`:

```python
def run_migrations() -> None:
    """Upgrade the current EVERTOLD_DATA_DIR database to head, exactly as prod boot does.

    The real Alembic replay, kept intact. No fixture in this file calls it any more -- they
    call `provision_schema()` -- so it is now reserved for the tests that assert on migration
    *behaviour* rather than merely needing a schema, all of which call it directly in a test
    body or from their own module-local fixture: test_migrations.py (model<->migration parity,
    downgrade round-trips, the unsubscribe-token backfill), test_ops_migrate.py,
    test_health.py, test_auth.py, test_dev_seed.py and the three import modules.
    """
    upgrade_to_head()
```

**3d. Rewire the three migrating fixtures.** Exactly three call sites change:

1. In `_app_client()`, replace `run_migrations()` with `provision_schema()`. Append to its
   docstring: *"Schema comes from the session template (`provision_schema`), not a per-client
   Alembic replay -- see that function for what the change trades away."*
2. In `db_session`, replace `run_migrations()` with `provision_schema()`. Change its docstring's
   first clause from `"A real app session -- migrated schema, ..."` to `"A real app session --
   head schema copied from the session template, WAL engine, before_flush stamping listener."`
3. In `instance`, delete both `(tmp_path / "data").mkdir(parents=True)` and `upgrade_to_head()`
   and put a single `provision_schema()` in their place — it creates the parent directory
   itself. Change its docstring's first line from `"A migrated, isolated instance: ..."` to
   `"An isolated instance at the head schema: EVERTOLD_DATA_DIR under tmp_path."`

`client`, `spa_client`, `app_db` and `blob_root` need no edit: they derive from the three above.

### Step 4 — New test module `backend/tests/test_schema_template.py`

**Model:** sonnet — fully specified below, modelled on `test_migrations.py`'s existing shape.

**File:** `C:\Users\localuser\dev\evertold\backend\tests\test_schema_template.py`, new.

Module docstring: *"The template must be indistinguishable from a real `alembic upgrade head`.
Everything else in the suite now trusts that; this is where it is checked."*

Imports: `sqlite3`, `hashlib`/`shutil` as needed, `pathlib.Path`, `pytest`, `sqlalchemy as sa`,
`from alembic.script import ScriptDirectory`, `from sqlalchemy.orm import Session`,
`from conftest import _schema_fingerprint, _versions_digest, provision_schema, run_migrations`,
`from evertold import db`, `from evertold.config import get_settings`,
`from evertold.migrations import alembic_config`, and
`from factories import make_entry, make_journal, make_person`.

Helper, local to this module:

```python
def _schema_objects(database: Path) -> set[tuple[str, str, str]]:
    """Every table, index, trigger and view in a SQLite file, with its defining SQL."""
    con = sqlite3.connect(database)
    try:
        rows = con.execute(
            "SELECT type, name, COALESCE(sql, '') FROM sqlite_master ORDER BY type, name"
        ).fetchall()
    finally:
        con.close()
    return {(str(t), str(n), str(s)) for t, n, s in rows}
```

| Test name | Setup | Expected |
|---|---|---|
| `test_provisioned_schema_is_identical_to_a_real_migration_run` | `db_session` fixture provisions dir A from the template; then in a second `tmp_path` dir B, `monkeypatch.setenv` + `get_settings.cache_clear()` + `db.reset_engine()` + `run_migrations()` | `_schema_objects(A) == _schema_objects(B)` — same tables, indexes, FTS5 shadow tables and triggers, same SQL text. The load-bearing assertion of the whole change. |
| `test_provisioned_database_is_stamped_at_head` | `db_session`; read `SELECT version_num FROM alembic_version` | equals `ScriptDirectory.from_config(alembic_config()).get_current_head()` |
| `test_fts5_triggers_still_fire_in_a_copied_database` | `db_session` + `make_person`/`make_journal`/`make_entry(body="lighthouse")` | `SELECT count(*) FROM entry_fts WHERE entry_fts MATCH 'lighthouse'` is `1` — proves the raw-SQL triggers survive `shutil.copy2`, not just the tables |
| `test_provision_schema_writes_exactly_the_database_url_path` | `monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))`, `get_settings.cache_clear()`, `db.reset_engine()`, then `provision_schema()` | the file at `Path(get_settings().database_url.removeprefix("sqlite:///"))` exists, and `sorted(p.name for p in (tmp_path / "data").iterdir()) == ["evertold.db"]` — no `-wal`/`-shm` copied in, and the target is derived from the URL rather than a second hardcoded filename |
| `test_provision_schema_isolates_sequential_data_dirs` | Mirrors `test_migrations.py::test_run_migrations_isolates_sequential_data_dirs`: provision dir A, insert a `Person`, `db.reset_engine()`; provision dir B, count `person` rows | A has 1, B has 0 — a copied template is a fresh database, not a shared one |
| `test_fingerprint_changes_when_a_migration_script_is_edited_in_place` | `shutil.copytree` the real `alembic/versions` into `tmp_path`; digest it; append `b"\n# edit\n"` to one `*.py`; digest again | the two digests differ — the property head-revision keying alone would miss |
| `test_fingerprint_embeds_the_head_revision` | call `_schema_fingerprint()` | `.startswith(f"{head}-")` and the suffix is 12 hex chars |

Do not import `_TEMPLATE_DB` directly (it is rebound by the fixture); go through
`provision_schema()`.

Per CLAUDE.md, hand this file plus `conftest.py` to the **qa-boundary-tester** agent with
`QA mode: race` — the risky surface is 16 workers contending on one `FileLock` and one
module global, not a pure function.

### Step 5 — Capture the AFTER timings

**Model:** sonnet — measurement only.

Re-run the two commands from Step 2 verbatim and record both wall-clock figures.

Note for the implementer: `just test-api` here is the measurement deliverable; `just check-fast`
in `/implement-plan` Step 5b is the gate and runs `test-api` again as part of lint+unit on both
stacks. That is one deliberate duplicate ~2m20s run, not a slip — the timing report is an
explicit deliverable of this plan and `check-fast` does not attribute wall-clock per recipe.

### Step 6 — Update `docs/TEST-PERFORMANCE.md`

**Model:** sonnet — prose edit driven by the numbers from Steps 2 and 5.

**File:** `C:\Users\localuser\dev\evertold\docs\TEST-PERFORMANCE.md`.

1. In §"Measurement baseline", update the `test-api (-n auto)`, `test-api (serial, no -n)` and
   `check-fast total` rows with the measured after-figures, and add a note line naming the tree
   they were measured against, in the same style as the existing *"Verified against the tree at
   `e217440` (2026-09-04)"* line.
2. Rewrite §T1's heading to past tense (`### T1. ~~Every DB-backed test replays all 19 Alembic
   migrations from scratch~~ — FIXED <date>`) and replace the `**Fix:**` paragraph with a short
   resolution block: what landed (`conftest.py::provision_schema` + `_schema_template`), the
   before/after table below, and the one-line statement that the model<->migration drift
   guarantee now rests on `test_migrations.py::test_migration_matches_metadata` alone, by
   design.
3. Add the before/after table:

   | Command | Before | After |
   |---|---|---|
   | `uv run pytest -q` (8-module serial slice, 315 tests) | 130.83s | *(from Step 5)* |
   | `just test-api` (`-x -q -n auto`) | *(from Step 2)* | *(from Step 5)* |
   | `uv run pytest -q` (whole suite, serial) | 18m08s | **not measured in-plan** — exceeds the 600s Bash cap in both states; run `cd backend && uv run pytest -q` by hand |

4. Leave the §"Sequencing" paragraph's claim about T1+T2 taking the loop to ~4 minutes in place
   only if the measured `check-fast` total supports it; otherwise correct the number to what was
   measured.

Do **not** touch `backend/tests/test_ci_workflow.py`: it pins justfile recipe *names and
dependencies*, none of which change here.

## Tests

New file `backend/tests/test_schema_template.py`; the table in Step 4 is the specification.
Shared fixtures come from `backend/tests/conftest.py` (`db_session`, `tmp_path`, `monkeypatch`)
and domain factories from `backend/tests/factories.py`.

Happy path: `test_provisioned_schema_is_identical_to_a_real_migration_run`.
Edge cases: `test_fts5_triggers_still_fire_in_a_copied_database` (raw-SQL objects survive the
copy), `test_provision_schema_isolates_sequential_data_dirs` (no cross-test bleed),
`test_fingerprint_changes_when_a_migration_script_is_edited_in_place` (the stale-template
failure mode), `test_provision_schema_writes_exactly_the_database_url_path` (no sidecars, path
derived from `database_url`).

No existing test's assertions change. `backend/tests/test_migrations.py` is not edited.

## Verification

From `C:\Users\localuser\dev\evertold`:

```
just check-fast
```

(`check-fast: lint-api test-api lint-web test-web` — ~5m15s, both stacks' lint and unit tests,
inside the 600s ceiling. Run once, in `/implement-plan` Step 5b after the qa-boundary-tester
handoff.)

Narrow commands the tier does not reach on its own, run from `C:\Users\localuser\dev\evertold\backend`:

```
uv run pytest -q tests/test_schema_template.py tests/test_migrations.py tests/test_checkpoint_store.py tests/test_db_optimize.py tests/test_health.py tests/test_ops_migrate.py
```

The xdist-contention path is not exercised by a serial run, so also confirm the shared template
under real parallelism:

```
uv run pytest -q -n auto tests/test_schema_template.py tests/test_checkpoint_store.py tests/test_entries_api.py
```

No Playwright specs are reachable from this change, so no `just check-e2e-smoke` invocation is
named. `just check-full` is the human's pre-push gate and must not be run from inside
`/implement-plan`.

Manual smoke, outside the plan run, to close the timing report:

```
cd backend && uv run pytest -q
```
