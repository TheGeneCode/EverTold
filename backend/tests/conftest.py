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

SPA_SHELL = "<html><body>spa-shell</body></html>"
SPA_ASSET = "console.log(1)"


@pytest.fixture(autouse=True)
def _reset_rate_limiter() -> Iterator[None]:
    """The limiter is a module-level singleton, so one test's attempts would otherwise
    eat into the next test's budget."""
    limiter.reset()
    yield
    limiter.reset()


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


def run_migrations() -> None:
    """Upgrade the current EVERTOLD_DATA_DIR database to head, exactly as prod boot does.

    Tests build their schema the same way `scripts/entrypoint.sh` does rather than via
    `create_all`, which both catches model<->migration drift and gives the suite the
    FTS5 table and triggers (raw SQL that `create_all` cannot produce).
    """
    upgrade_to_head()


@contextmanager
def _app_client() -> Iterator[TestClient]:
    """Build a TestClient against a freshly configured app.

    Settings are `lru_cache`d and the engine is a module global, so both must be cleared
    around every client — otherwise a test silently reuses the previous test's data dir.
    """
    get_settings.cache_clear()
    db.reset_engine()
    run_migrations()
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
    """A real app session — migrated schema, WAL engine, before_flush stamping listener."""
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()
    db.reset_engine()
    try:
        run_migrations()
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
    """A migrated, isolated instance: EVERTOLD_DATA_DIR under tmp_path.

    Settings cache cleared, engine reset both before and after so no test leaks an open
    handle onto tmp_path. Shared by the checkpoint store and CLI test modules.
    """
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()
    db.reset_engine()
    (tmp_path / "data").mkdir(parents=True)
    upgrade_to_head()
    yield tmp_path / "data"
    db.reset_engine()
    get_settings.cache_clear()
