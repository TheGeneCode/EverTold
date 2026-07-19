import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from evertold import __version__
from evertold.main import create_app


def test_health_returns_ok(client: TestClient) -> None:
    response = client.get("/api/health")

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["version"] == __version__
    assert payload["database"]["connected"] is True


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
    assert response.headers["location"] == "http://testserver/api/health"


def test_health_surfaces_error_when_db_file_path_is_a_directory(
    client: TestClient, tmp_path: Path
) -> None:
    """The DB path colliding with an existing directory (e.g. a bad volume mount)
    is not caught anywhere; it should fail loudly rather than report status: ok."""
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "evertold.db").mkdir()

    with pytest.raises(OperationalError):
        client.get("/api/health")


def test_health_surfaces_error_when_data_dir_path_is_a_file(
    client: TestClient, tmp_path: Path
) -> None:
    """If EVERTOLD_DATA_DIR points at an existing regular file, mkdir(parents=True,
    exist_ok=True) cannot create the directory and raises; confirm it isn't
    silently swallowed."""
    (tmp_path / "data").write_bytes(b"not a directory")

    with pytest.raises(FileExistsError):
        client.get("/api/health")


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
