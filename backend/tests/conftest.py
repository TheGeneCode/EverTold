from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from evertold import db
from evertold.config import get_settings
from evertold.models import Base, RevCounter

SPA_SHELL = "<html><body>spa-shell</body></html>"
SPA_ASSET = "console.log(1)"


@contextmanager
def _app_client() -> Iterator[TestClient]:
    """Build a TestClient against a freshly configured app.

    Settings are `lru_cache`d and the engine is a module global, so both must be cleared
    around every client — otherwise a test silently reuses the previous test's data dir.
    """
    get_settings.cache_clear()
    db.reset_engine()
    from evertold.main import create_app

    try:
        with TestClient(create_app()) as test_client:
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


def _seed_rev_counter(engine: Engine) -> None:
    """Insert the singleton rev_counter row.

    The phase-3 migration takes this over; until then `create_all` builds the table but
    nothing populates it, and `next_rev()` fails loudly on the missing row (by design).
    """
    with Session(engine) as session:
        session.add(RevCounter(id=1, value=0))
        session.commit()


@pytest.fixture
def db_session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Session]:
    """A real app session — WAL engine plus the before_flush stamping listener."""
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()
    db.reset_engine()
    try:
        engine = db.get_engine()
        Base.metadata.create_all(engine)
        _seed_rev_counter(engine)
        with db.session_scope() as session:
            yield session
    finally:
        db.reset_engine()
        get_settings.cache_clear()


@pytest.fixture
def spa_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    """Production shape: the app also serves a built SPA from `EVERTOLD_STATIC_DIR`."""
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("EVERTOLD_STATIC_DIR", str(build_fake_spa(tmp_path / "static")))
    with _app_client() as test_client:
        yield test_client
