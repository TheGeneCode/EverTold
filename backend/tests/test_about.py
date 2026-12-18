"""`GET /api/about` — the AGPL-3.0 §13 source offer — and the `source_url` setting behind it."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from evertold import __version__, db
from evertold.config import Settings, get_settings
from evertold.main import create_app

UPSTREAM_SOURCE_URL = "https://github.com/TheGeneCode/EverTold"


def test_about_reports_version_licence_and_default_source(client: TestClient) -> None:
    response = client.get("/api/about")

    assert response.status_code == 200
    payload = response.json()
    assert payload["name"] == "Evertold"
    assert payload["version"] == __version__
    assert payload["licence"] == "AGPL-3.0-or-later"
    assert payload["source_url"] == UPSTREAM_SOURCE_URL


def test_about_follows_configured_source_url(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A fork operator meets their AGPL obligation by setting one env var.

    `get_settings()` is lru-cached: the `finally` clear is what stops this override leaking
    into every later test in the worker.
    """
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("EVERTOLD_SOURCE_URL", "https://example.org/our-fork")
    get_settings.cache_clear()
    db.reset_engine()
    try:
        with TestClient(create_app()) as fork_client:
            response = fork_client.get("/api/about")
    finally:
        db.reset_engine()
        get_settings.cache_clear()

    assert response.status_code == 200
    assert response.json()["source_url"] == "https://example.org/our-fork"


def test_about_needs_no_session(client: TestClient) -> None:
    """A signed-out visitor is a network user too; an auth dependency here breaks the offer."""
    assert not client.cookies

    response = client.get("/api/about")

    assert response.status_code == 200


@pytest.mark.parametrize("value", ["", "github.com/x", "ftp://example.org/x", "/relative"])
def test_source_url_must_be_absolute_http(value: str) -> None:
    with pytest.raises(ValidationError, match="EVERTOLD_SOURCE_URL"):
        Settings(source_url=value)


def test_source_url_accepts_plain_http_lan_address() -> None:
    assert Settings(source_url="http://lan.example/src").source_url == "http://lan.example/src"
