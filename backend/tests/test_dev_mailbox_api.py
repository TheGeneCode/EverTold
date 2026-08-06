"""`GET /api/dev/mailbox`: gated by EVERTOLD_DEV_MAILBOX_API, off by default."""

import json
from pathlib import Path

import pytest
from conftest import _app_client
from fastapi.testclient import TestClient


def test_mailbox_route_is_absent_by_default(client: TestClient) -> None:
    response = client.get("/api/dev/mailbox")

    assert response.status_code == 404


def test_mailbox_route_lists_messages_when_enabled(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("EVERTOLD_DEV_MAILBOX_API", "true")
    mailbox_dir = tmp_path / "data" / "dev-mail"
    mailbox_dir.mkdir(parents=True)
    (mailbox_dir / "20260101T000000000000-aaaaaaaa.json").write_text(
        json.dumps({"to": "a@example.com"}), encoding="utf-8"
    )
    (mailbox_dir / "20260102T000000000000-bbbbbbbb.json").write_text(
        json.dumps({"to": "b@example.com"}), encoding="utf-8"
    )

    with _app_client() as test_client:
        response = test_client.get("/api/dev/mailbox")

    assert response.status_code == 200
    body = response.json()
    assert len(body) == 2
    assert body[0]["to"] == "b@example.com"
    assert body[1]["to"] == "a@example.com"


def test_mailbox_route_skips_unparseable_files(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("EVERTOLD_DEV_MAILBOX_API", "true")
    mailbox_dir = tmp_path / "data" / "dev-mail"
    mailbox_dir.mkdir(parents=True)
    (mailbox_dir / "20260101T000000000000-good.json").write_text(
        json.dumps({"to": "a@example.com"}), encoding="utf-8"
    )
    (mailbox_dir / "20260102T000000000000-bad.json").write_text("not json", encoding="utf-8")

    with _app_client() as test_client:
        response = test_client.get("/api/dev/mailbox")

    assert response.status_code == 200
    assert len(response.json()) == 1
