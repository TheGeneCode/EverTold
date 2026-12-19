import hashlib
import os
import shutil
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

import pytest
from alembic.script import ScriptDirectory
from factories import SETUP_CODE
from fastapi.testclient import TestClient
from filelock import FileLock
from sqlalchemy.orm import Session

from evertold import db
from evertold.auth.ratelimit import limiter
from evertold.config import get_settings
from evertold.importer.reader import reclaim_archive_files
from evertold.migrations import alembic_config, upgrade_to_head
from evertold.models.base import new_id

SPA_SHELL = "<html><body>spa-shell</body></html>"
SPA_ASSET = "console.log(1)"
# The dev-seed session cookie for tests that boot with EVERTOLD_DEV_SEED=1. Settings refuses the
# flag without a private token, so tests must supply one.
DEV_TOKEN = "test-only-dev-session-token"


def pytest_configure(config: pytest.Config) -> None:
    """Mirror the justfile's `unexport PSModulePath` for a pytest started straight from pwsh 7.

    The script tests spawn Windows PowerShell 5.1 with `os.environ`; an inherited pwsh 7
    PSModulePath makes 5.1 load the wrong Microsoft.PowerShell.Utility (no Get-FileHash). The
    justfile comment above `unexport PSModulePath` has the full mechanism."""
    os.environ.pop("PSModulePath", None)


@pytest.fixture(autouse=True)
def _reset_rate_limiter() -> Iterator[None]:
    """The limiter is a module-level singleton, so one test's attempts would otherwise
    eat into the next test's budget."""
    limiter.reset()
    yield
    limiter.reset()


@pytest.fixture(autouse=True)
def _reclaim_import_archives() -> Iterator[None]:
    """Every `read_archive_bytes()` spool this test creates is unlinked when it ends.

    See `reader.py::reclaim_archive_files` — that function documents why the production
    caller can't do this itself (the returned `Archive.source` must outlive the call), and why
    the test suite, which never revisits the file to unlink it, needs its own owner instead.
    """
    with reclaim_archive_files():
        yield


@pytest.fixture(autouse=True)
def _disable_cadence_scheduler(monkeypatch: pytest.MonkeyPatch) -> None:
    """Never let the `TestClient` lifespan spin a real background scheduler thread.

    The cadence tick is exercised by calling `run_cadence_tick` directly (see
    test_cadence_tick.py); a live BackgroundScheduler in every app-backed test would leak
    threads across the suite and could fire a real tick mid-assertion. Autouse and set before
    any fixture builds the app, so `get_settings()` reads it disabled."""
    monkeypatch.setenv("EVERTOLD_CADENCE_ENABLED", "false")


@pytest.fixture(autouse=True)
def _disable_email_worker(monkeypatch: pytest.MonkeyPatch) -> None:
    """Same reason as the cadence scheduler: no real background thread inside a TestClient
    lifespan. `run_email_tick` is called directly (test_mail_worker.py)."""
    monkeypatch.setenv("EVERTOLD_MAIL_ENABLED", "false")


@pytest.fixture(autouse=True)
def _fixed_setup_code(monkeypatch: pytest.MonkeyPatch) -> None:
    """First-run bootstrap needs a setup code; pin it so tests never mint one
    into a data dir or have to read the log."""
    monkeypatch.setenv("EVERTOLD_SETUP_CODE", SETUP_CODE)


@pytest.fixture(autouse=True)
def _disable_db_optimize_job(monkeypatch: pytest.MonkeyPatch) -> None:
    """Same reason as the cadence scheduler and the email worker: no real background thread
    inside a TestClient lifespan. Without this the maintenance job would be the one enabled
    job left, so `main.py::_lifespan` would start a scheduler for every app-backed test even
    though the other two are off. `run_optimize_tick` is called directly
    (test_db_optimize.py)."""
    monkeypatch.setenv("EVERTOLD_DB_OPTIMIZE_ENABLED", "false")


@pytest.fixture
def mailbox(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Turns on the dev file mailbox so the queue and the worker see a real transport.

    Shared by every mail test module (queue, worker, producers, context, and the cadence and
    notification hooks) — `enqueue()` is a no-op without a transport, so a producer test that
    forgets this fixture would pass by asserting nothing happened.

    Request it *before* `db_session` in a test's parameter list so EVERTOLD_DATA_DIR is
    already set by the time this fixture's env vars need to combine with it.

    Also covers the digest sweep: `EVERTOLD_MAIL_ENABLED=false` (the suite-wide default) gates
    both the cadence/email scheduler *and* the digest one in `main.py::_lifespan`, so no
    separate `_disable_digest_sweep` fixture exists — `run_digest_tick` is exercised directly
    (test_digest_tick.py), the same way `run_cadence_tick` and `run_email_tick` are.
    """
    monkeypatch.setenv("EVERTOLD_MAIL_ENABLED", "true")
    monkeypatch.setenv("EVERTOLD_DEV_MAILBOX", "true")
    get_settings.cache_clear()
    yield tmp_path / "data" / "dev-mail"
    get_settings.cache_clear()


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
    (scratch / "evertold.db").replace(target)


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


def insert_orphan_entry(db_path: Path) -> None:
    """Commit one `entry` row whose `journal_id` points at no journal.

    The shape a half-applied migration leaves behind: `PRAGMA integrity_check` stays `ok`, only
    `PRAGMA foreign_key_check` sees it.
    """
    now = datetime.now(UTC).replace(tzinfo=None).isoformat()
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("PRAGMA foreign_keys=OFF")
        conn.execute(
            "INSERT INTO entry "
            "(id, rev, created_at, updated_at, journal_id, body, status, visibility, "
            "occurred_precision) VALUES (?, 0, ?, ?, 'does-not-exist', '', 'draft', "
            "'standing', 'unknown')",
            (new_id(), now, now),
        )
        conn.commit()
    finally:
        conn.close()


@contextmanager
def _app_client() -> Iterator[TestClient]:
    """Build a TestClient against a freshly configured app.

    Settings are `lru_cache`d and the engine is a module global, so both must be cleared
    around every client — otherwise a test silently reuses the previous test's data dir.

    Schema comes from the session template (`provision_schema`), not a per-client Alembic
    replay -- see that function for what the change trades away.
    """
    get_settings.cache_clear()
    db.reset_engine()
    provision_schema()
    from evertold.main import create_app

    try:
        # https, not the default http: the session cookie is `Secure`, and a client on a
        # plain-http origin silently drops it — every authenticated test would then 401
        # for the wrong reason.
        with TestClient(create_app(), base_url="https://testserver") as test_client:
            yield test_client
    finally:
        db.reset_engine()
        get_settings.cache_clear()


def build_fake_spa(static_dir: Path) -> Path:
    """Create a minimal stand-in for `frontend/build` (shell + one hashed asset)."""
    static_dir.mkdir(parents=True, exist_ok=True)
    (static_dir / "index.html").write_text(SPA_SHELL, encoding="utf-8")
    asset = static_dir / "_app" / "immutable" / "app.js"
    asset.parent.mkdir(parents=True, exist_ok=True)
    asset.write_text(SPA_ASSET, encoding="utf-8")
    return static_dir


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    """API-only app: no static dir configured."""
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    with _app_client() as test_client:
        yield test_client


@pytest.fixture
def db_session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Session]:
    """A real app session — head schema copied from the session template, WAL engine,
    before_flush stamping listener."""
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()
    db.reset_engine()
    try:
        provision_schema()
        with db.session_scope() as session:
            yield session
    finally:
        db.reset_engine()
        get_settings.cache_clear()


@contextmanager
def second_database(
    held: Session, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Session]:
    """Repoint the app at a fresh, migrated database under `data_dir`; yield a session on it.

    For determinism tests that compare two independent worlds. `held` (the test's
    `db_session`) is closed first, and that ordering is the point: `reset_engine()` disposes
    the pool, but `Engine.dispose()` does not close a connection that is checked out at the
    time -- it is checked back into the orphaned pool later, nothing ever closes it there,
    and GC reports it as `ResourceWarning: unclosed database` in whichever test runs next.
    Closing the session first returns its connection to the live pool while `dispose()` can
    still close it. Values already read from `held` stay usable (`expire_on_commit=False`).
    """
    held.close()
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(data_dir))
    get_settings.cache_clear()
    db.reset_engine()
    try:
        upgrade_to_head()
        with db.session_scope() as session:
            yield session
    finally:
        db.reset_engine()
        get_settings.cache_clear()


@pytest.fixture
def blob_root(db_session: Session) -> Path:
    """The attachment store root for the current test's isolated data dir."""
    root = get_settings().attachment_root
    root.mkdir(parents=True, exist_ok=True)
    return root


@pytest.fixture
def app_db(client: TestClient) -> Iterator[Session]:
    """A session on the same database the `client` fixture configured.

    Must be requested *together with* `client` — it relies on that fixture having set
    EVERTOLD_DATA_DIR, cleared the settings cache, and migrated. Requesting it alone
    would bind to whatever engine happened to be configured.
    """
    with db.session_scope() as session:
        yield session


@pytest.fixture
def spa_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    """Production shape: the app also serves a built SPA from `EVERTOLD_STATIC_DIR`."""
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("EVERTOLD_STATIC_DIR", str(build_fake_spa(tmp_path / "static")))
    with _app_client() as test_client:
        yield test_client


@pytest.fixture
def instance(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """An isolated instance at the head schema: EVERTOLD_DATA_DIR under tmp_path.

    Settings cache cleared, engine reset both before and after so no test leaks an open
    handle onto tmp_path. Shared by the checkpoint store and CLI test modules.
    """
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()
    db.reset_engine()
    provision_schema()
    yield tmp_path / "data"
    db.reset_engine()
    get_settings.cache_clear()
