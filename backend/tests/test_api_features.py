"""Feature-switch routes: what anyone may read, what only the Steward may change."""

from collections.abc import Iterator

import pytest
from factories import login_as, make_entry, make_grant, make_journal, make_person, make_steward
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from evertold.config import get_settings
from evertold.models import EntryStatus, GrantRole

TOKEN = "f" * 40
WEBM = b"\x1a\x45\xdf\xa3" + b"voice-bytes" * 8


@pytest.fixture
def worker_token(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("EVERTOLD_TRANSCRIBER_TOKEN", TOKEN)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_features_default_on_for_any_role(
    client: TestClient, app_db: Session, worker_token: None
) -> None:
    journaler = make_person(app_db, name="Mary")
    journal = make_journal(app_db, journaler)
    viewer = make_person(app_db, name="Ruth")
    make_grant(app_db, journal, viewer, role=GrantRole.viewer)
    for person in (journaler, viewer):
        login_as(client, app_db, person)
        response = client.get("/api/features")
        assert response.status_code == 200
        assert response.json() == {
            "voice_recording": True,
            "transcription": True,
            "transcriber_missing": False,
        }


def test_features_effective_transcription_false_without_token(
    client: TestClient, app_db: Session
) -> None:
    login_as(client, app_db, make_person(app_db))
    assert client.get("/api/features").json() == {
        "voice_recording": True,
        "transcription": False,
        "transcriber_missing": False,
    }


def test_admin_features_steward_only(client: TestClient, app_db: Session) -> None:
    login_as(client, app_db, make_person(app_db, name="Mary"))
    assert client.patch("/api/admin/features", json={"voice_recording": False}).status_code == 403
    assert client.get("/api/admin/features").status_code == 403


def test_admin_patch_changes_only_sent_keys(
    client: TestClient, app_db: Session, worker_token: None
) -> None:
    login_as(client, app_db, make_steward(app_db))
    response = client.patch("/api/admin/features", json={"voice_recording": False})
    assert response.status_code == 200
    assert response.json() == {
        "voice_recording": False,
        "transcription_switch": True,
        "transcription_host_ready": True,
        "transcriber_missing": False,
        "transcriber_last_contact_at": None,
        "recordings_waiting": 0,
    }
    assert client.get("/api/features").json()["voice_recording"] is False
    assert client.get("/api/admin/features").json()["transcription_switch"] is True


def test_audio_upload_accepted_when_voice_switch_off(client: TestClient, app_db: Session) -> None:
    steward = make_steward(app_db)
    journaler = make_person(app_db, name="Mary")
    entry = make_entry(app_db, make_journal(app_db, journaler), status=EntryStatus.published)
    login_as(client, app_db, steward)
    off = {"voice_recording": False, "transcription_switch": False}
    client.patch("/api/admin/features", json=off)

    login_as(client, app_db, journaler)
    response = client.post(
        f"/api/entries/{entry.id}/attachments",
        files={"file": ("voice.webm", WEBM, "audio/webm")},
    )
    assert response.status_code == 201
    assert response.json()["transcript_status"] == "none"
