"""Worker API: auth, 404-when-off, lease fencing, the full cycle. Domain rules live in
`test_attachment_transcripts.py`; this file proves the HTTP boundary."""

from collections.abc import Iterator
from datetime import timedelta

import pytest
from factories import login_as, make_entry, make_journal, make_person, make_steward
from fastapi.testclient import TestClient
from sqlalchemy import update
from sqlalchemy.orm import Session

from evertold.attachments import blobs
from evertold.attachments import service as attachments_service
from evertold.config import get_settings
from evertold.features import set_features
from evertold.models import Attachment, EntryStatus
from evertold.models.base import utcnow

TOKEN = "w" * 40
AUTH = {"Authorization": f"Bearer {TOKEN}"}
WEBM = b"\x1a\x45\xdf\xa3" + b"voice-bytes" * 8
CLAIM = "/api/transcriber/claim"


@pytest.fixture
def worker_token(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("EVERTOLD_TRANSCRIBER_TOKEN", TOKEN)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _upload_recording(client: TestClient, db: Session) -> tuple[str, str]:
    """A Journaler signed in on `client` uploads a recording; returns (entry_id, attachment_id)."""
    journaler = make_person(db, name="Mary")
    journal = make_journal(db, journaler)
    entry = make_entry(db, journal, status=EntryStatus.published)
    login_as(client, db, journaler)
    response = client.post(
        f"/api/entries/{entry.id}/attachments",
        files={"file": ("voice.webm", WEBM, "audio/webm")},
        data={"duration_ms": "5000"},
    )
    assert response.status_code == 201, response.text
    return entry.id, response.json()["id"]


def test_transcriber_routes_404_when_off(client: TestClient) -> None:
    assert client.post(CLAIM, headers=AUTH).status_code == 404


def test_transcriber_routes_404_when_steward_switch_off(
    client: TestClient, app_db: Session, worker_token: None
) -> None:
    set_features(app_db, transcription=False)
    assert client.post(CLAIM, headers=AUTH).status_code == 404
    set_features(app_db, transcription=True)
    assert client.post(CLAIM, headers=AUTH).status_code == 204


def test_transcriber_bad_token_401_and_rate_limited(client: TestClient, worker_token: None) -> None:
    bad = {"Authorization": "Bearer " + "x" * 40}
    statuses = [client.post(CLAIM, headers=bad).status_code for _ in range(21)]
    assert statuses[:20] == [401] * 20
    assert statuses[20] == 429
    # Blocked even with the right token until the window passes.
    assert client.post(CLAIM, headers=AUTH).status_code == 429


def test_transcriber_claim_empty_204(client: TestClient, worker_token: None) -> None:
    response = client.post(CLAIM, headers=AUTH)
    assert response.status_code == 204
    assert response.content == b""


def test_transcriber_full_cycle(client: TestClient, app_db: Session, worker_token: None) -> None:
    _, attachment_id = _upload_recording(client, app_db)

    job = client.post(CLAIM, headers=AUTH).json()
    assert job["attachment_id"] == attachment_id
    lease = job["lease_id"]

    blob = client.get(
        f"/api/transcriber/jobs/{attachment_id}/blob", params={"lease_id": lease}, headers=AUTH
    )
    assert blob.status_code == 200
    assert blob.content == WEBM
    assert blob.headers["cache-control"] == "no-store"
    assert blob.headers["content-disposition"] == f'attachment; filename="{attachment_id}.webm"'

    done = client.post(
        f"/api/transcriber/jobs/{attachment_id}/result",
        json={"lease_id": lease, "transcript": "Hello there.", "engine": "test/1"},
        headers=AUTH,
    )
    assert done.status_code == 204

    pulled = client.post("/api/sync/pull", json={"cursor": 0}).json()
    [attachment] = pulled["entries"][0]["attachments"]
    assert attachment["transcript"] == "Hello there."
    assert attachment["transcript_status"] == "done"
    assert attachment["transcript_source"] == "machine"
    assert "transcript_lease_id" not in attachment


def test_transcriber_result_with_stale_lease_409(
    client: TestClient, app_db: Session, worker_token: None
) -> None:
    _, attachment_id = _upload_recording(client, app_db)
    old = client.post(CLAIM, headers=AUTH).json()["lease_id"]

    app_db.execute(
        update(Attachment).values(transcript_lease_expires_at=utcnow() - timedelta(minutes=1))
    )
    app_db.commit()
    new = client.post(CLAIM, headers=AUTH).json()["lease_id"]
    assert new != old

    stale = client.post(
        f"/api/transcriber/jobs/{attachment_id}/result",
        json={"lease_id": old, "transcript": "late"},
        headers=AUTH,
    )
    assert stale.status_code == 409


def test_transcriber_routes_ignore_session_cookie(
    client: TestClient, app_db: Session, worker_token: None
) -> None:
    login_as(client, app_db, make_steward(app_db))
    assert client.post(CLAIM).status_code == 401


def _claim_job(client: TestClient, app_db: Session) -> tuple[str, str]:
    _, attachment_id = _upload_recording(client, app_db)
    return attachment_id, client.post(CLAIM, headers=AUTH).json()["lease_id"]


def test_transcriber_off_404_beats_bad_token_401(client: TestClient) -> None:
    bad = {"Authorization": "Bearer " + "x" * 40}
    assert client.post(CLAIM, headers=bad).status_code == 404
    assert client.post(CLAIM).status_code == 404


def test_transcriber_blob_wrong_lease_409(
    client: TestClient, app_db: Session, worker_token: None
) -> None:
    attachment_id, _ = _claim_job(client, app_db)
    response = client.get(
        f"/api/transcriber/jobs/{attachment_id}/blob",
        params={"lease_id": "0" * 36},
        headers=AUTH,
    )
    assert response.status_code == 409


def test_transcriber_blob_lease_id_wrong_length_422(
    client: TestClient, app_db: Session, worker_token: None
) -> None:
    attachment_id, _ = _claim_job(client, app_db)
    response = client.get(
        f"/api/transcriber/jobs/{attachment_id}/blob",
        params={"lease_id": "short"},
        headers=AUTH,
    )
    assert response.status_code == 422


def test_transcriber_blob_missing_on_disk_404(
    client: TestClient, app_db: Session, worker_token: None
) -> None:
    attachment_id, lease = _claim_job(client, app_db)
    attachment = app_db.get(Attachment, attachment_id)
    assert attachment is not None
    blobs.blob_path(attachments_service.attachment_root(), attachment.sha256).unlink()
    response = client.get(
        f"/api/transcriber/jobs/{attachment_id}/blob", params={"lease_id": lease}, headers=AUTH
    )
    assert response.status_code == 404


def test_transcriber_fail_then_stale_lease_409(
    client: TestClient, app_db: Session, worker_token: None
) -> None:
    attachment_id, lease = _claim_job(client, app_db)
    url = f"/api/transcriber/jobs/{attachment_id}/fail"
    first = client.post(url, json={"lease_id": lease, "reason": "bad audio"}, headers=AUTH)
    assert first.status_code == 204
    # The failure releases the lease; reusing it is fenced off.
    again = client.post(url, json={"lease_id": lease, "reason": "again"}, headers=AUTH)
    assert again.status_code == 409


def test_authenticated_call_ends_missing_and_refused_call_does_not(
    client: TestClient, app_db: Session, worker_token: None
) -> None:
    _upload_recording(client, app_db)
    assert client.get("/api/features").json()["transcriber_missing"] is True

    assert client.post(CLAIM, headers={"Authorization": "Bearer nope"}).status_code == 401
    assert client.get("/api/features").json()["transcriber_missing"] is True

    # The blob route, with a lease nobody holds: any authenticated call proves a worker lives.
    refused = client.get(
        "/api/transcriber/jobs/unknown/blob", params={"lease_id": "x" * 36}, headers=AUTH
    )
    assert refused.status_code == 409
    assert client.get("/api/features").json()["transcriber_missing"] is False

    login_as(client, app_db, make_steward(app_db))
    admin = client.get("/api/admin/features").json()
    assert admin["transcriber_missing"] is False
    assert admin["transcriber_last_contact_at"] is not None
    assert admin["recordings_waiting"] == 1
