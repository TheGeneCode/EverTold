from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from evertold import db
from evertold.config import get_settings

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


@pytest.fixture
def spa_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    """Production shape: the app also serves a built SPA from `EVERTOLD_STATIC_DIR`."""
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("EVERTOLD_STATIC_DIR", str(build_fake_spa(tmp_path / "static")))
    with _app_client() as test_client:
        yield test_client
