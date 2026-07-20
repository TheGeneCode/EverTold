import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from conftest import run_migrations
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from evertold import __version__, db
from evertold.config import get_settings
from evertold.main import create_app


def test_health_returns_ok(client: TestClient) -> None:
    response = client.get("/api/health")

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["version"] == __version__
    assert payload["database"]["connected"] is True


def test_health_reports_applied_schema_revision(client: TestClient) -> None:
    """The fixture migrates to head, so health must report that revision, not null."""
    response = client.get("/api/health")

    revision = response.json()["database"]["schema_revision"]
    assert revision is not None
    with db.session_scope() as session:
        expected = session.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    assert revision == expected


def test_health_degrades_schema_revision_to_none_when_unmigrated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A database file that exists but was never migrated (no alembic_version table)
    is a degraded-health signal, not a 500: schema_revision reports None instead."""
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()
    db.reset_engine()
    try:
        with TestClient(create_app()) as unmigrated_client:
            response = unmigrated_client.get("/api/health")
    finally:
        db.reset_engine()
        get_settings.cache_clear()

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["database"]["schema_revision"] is None


def test_wal_mode_active(client: TestClient) -> None:
    response = client.get("/api/health")

    assert response.json()["database"]["journal_mode"] == "wal"


def test_data_dir_and_wal_file_created(client: TestClient, tmp_path: Path) -> None:
    client.get("/api/health")

    db_path = tmp_path / "data" / "evertold.db"
    assert db_path.exists()

    connection = sqlite3.connect(db_path)
    try:
        journal_mode = connection.execute("PRAGMA journal_mode").fetchone()[0]
    finally:
        connection.close()
    assert journal_mode == "wal"


def test_unknown_api_path_is_404(client: TestClient) -> None:
    response = client.get("/api/nope")

    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/json")


def test_root_path_is_404_before_spa_fallback_exists(client: TestClient) -> None:
    """No catch-all route is mounted yet (phase 3 adds SPA serving); document the
    current 404 so a future fallback route can be checked against this baseline."""
    response = client.get("/")

    assert response.status_code == 404


def test_health_wrong_method_is_405(client: TestClient) -> None:
    response = client.post("/api/health")

    assert response.status_code == 405
    assert response.headers["allow"] == "GET"


def test_health_trailing_slash_redirects_to_canonical_path(client: TestClient) -> None:
    response = client.get("/api/health/", follow_redirects=False)

    assert response.status_code == 307
    # Scheme-agnostic: the test client speaks https so `Secure` session cookies survive.
    assert response.headers["location"].endswith("//testserver/api/health")


def _boot_with_data_dir(data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Boot the app the way production does: migrate, then build the app.

    These paths are broken on purpose, so this never reaches a request — the point is
    that the failure is loud. Since phase 3 the schema is built by `alembic upgrade head`
    at boot (mirroring `scripts/entrypoint.sh`, which restart-loops on failure), so a
    bad database path now fails during migration rather than on the first request.
    """
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(data_dir))
    get_settings.cache_clear()
    db.reset_engine()
    try:
        run_migrations()
        create_app()
    finally:
        db.reset_engine()
        get_settings.cache_clear()


def test_boot_surfaces_error_when_db_file_path_is_a_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The DB path colliding with an existing directory (e.g. a bad volume mount)
    is not caught anywhere; it should fail loudly rather than serve status: ok."""
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "evertold.db").mkdir()

    with pytest.raises(OperationalError):
        _boot_with_data_dir(data_dir, monkeypatch)


def test_boot_surfaces_error_when_data_dir_path_is_a_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If EVERTOLD_DATA_DIR points at an existing regular file, mkdir(parents=True,
    exist_ok=True) cannot create the directory and raises; confirm it isn't
    silently swallowed."""
    data_dir = tmp_path / "data"
    data_dir.write_bytes(b"not a directory")

    with pytest.raises((FileExistsError, NotADirectoryError)):
        _boot_with_data_dir(data_dir, monkeypatch)


def test_concurrent_health_requests_all_succeed(client: TestClient) -> None:
    """Stress the WAL + busy_timeout configuration under concurrent readers."""

    def fetch(_: int) -> int:
        return client.get("/api/health").status_code

    with ThreadPoolExecutor(max_workers=10) as pool:
        statuses = list(pool.map(fetch, range(20)))

    assert statuses == [200] * 20


def test_create_app_returns_independent_instances(client: TestClient) -> None:
    """create_app() is a factory, not a memoized singleton like get_settings()."""
    app_a = create_app()
    app_b = create_app()

    assert app_a is not app_b
