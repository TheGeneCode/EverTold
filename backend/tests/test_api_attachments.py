"""Attachment API routes: upload, blob, caption, trash, restore.

The service layer (`test_attachment_service.py`) carries every domain rule; this file proves
the router wires it up, that multipart and blob streaming work, and that the body-limit
middleware ceilings are correctly wired.
"""

import hashlib
import logging
from dataclasses import dataclass

import pytest
from factories import (
    login_as,
    make_audience,
    make_entry,
    make_grant,
    make_journal,
    make_person,
    share_entry,
)
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from evertold.attachments import blobs
from evertold.config import get_settings
from evertold.models import Attachment, EntryStatus, Grant, GrantRole, Person, Visibility
from evertold.models.base import new_id

# Magic bytes for media sniffing
JPEG_MAGIC = b"\xff\xd8\xff\xe0"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
HTML_MAGIC = b"<html>"

# Padding to reach specific sizes
JPEG_1KiB = JPEG_MAGIC + b"\x00" * (1024 - len(JPEG_MAGIC))
PNG_32B = PNG_MAGIC + b"\x00" * (32 - len(PNG_MAGIC))
HTML_BYTES = HTML_MAGIC + b"\x00" * 50


@dataclass
class Family:
    """Mary is the journaler; Ruth is a granted viewer; Eve is a stranger."""

    mary: Person
    ruth: Person
    eve: Person
    journal_id: str
    entry_id: str


def _family(session: Session) -> Family:
    """Build a journaler, a viewer with grant+share, and a stranger."""
    mary = make_person(session, name="Mary")
    ruth = make_person(session, name="Ruth")
    eve = make_person(session, name="Eve")
    journal = make_journal(session, mary, title="Mary's journal")
    make_audience(session, journal, [ruth], name="family", default=True)
    make_grant(session, journal, ruth, role=GrantRole.viewer)
    entry = make_entry(
        session, journal, status=EntryStatus.published, visibility=Visibility.standing
    )
    return Family(mary=mary, ruth=ruth, eve=eve, journal_id=journal.id, entry_id=entry.id)


def _family_custom(session: Session) -> Family:
    """Build a journaler, a viewer with grant+custom share, and a stranger."""
    mary = make_person(session, name="Mary")
    ruth = make_person(session, name="Ruth")
    eve = make_person(session, name="Eve")
    journal = make_journal(session, mary, title="Mary's journal")
    make_grant(session, journal, ruth, role=GrantRole.viewer)
    entry = make_entry(session, journal, status=EntryStatus.published, visibility=Visibility.custom)
    share_entry(session, entry, person=ruth)
    return Family(mary=mary, ruth=ruth, eve=eve, journal_id=journal.id, entry_id=entry.id)


# --- Upload tests ----


def test_upload_returns_201_and_metadata(client: TestClient, app_db: Session) -> None:
    """Upload a JPEG returns 201 with correct metadata."""
    fam = _family(app_db)
    login_as(client, app_db, fam.mary)

    response = client.post(
        f"/api/entries/{fam.entry_id}/attachments",
        files={"file": ("photo.jpg", JPEG_1KiB, "image/jpeg")},
    )

    assert response.status_code == 201
    body = response.json()
    assert body["kind"] == "photo"
    assert body["mime"] == "image/jpeg"
    assert body["size_bytes"] == 1024
    assert body["sha256"] == hashlib.sha256(JPEG_1KiB).hexdigest()
    assert body["original_filename"] == "photo.jpg"

    # Verify blob is on disk
    assert blobs.exists(get_settings().attachment_root, body["sha256"])


def test_upload_accepts_width_height(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    login_as(client, app_db, fam.mary)

    response = client.post(
        f"/api/entries/{fam.entry_id}/attachments",
        files={"file": ("photo.jpg", JPEG_1KiB, "image/jpeg")},
        data={"width": "1600", "height": "1200"},
    )

    assert response.status_code == 201
    assert (response.json()["width"], response.json()["height"]) == (1600, 1200)


def test_upload_rejects_out_of_range_width(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    login_as(client, app_db, fam.mary)

    response = client.post(
        f"/api/entries/{fam.entry_id}/attachments",
        files={"file": ("photo.jpg", JPEG_1KiB, "image/jpeg")},
        data={"width": "0", "height": "10"},
    )

    assert response.status_code == 422


def test_upload_rejects_non_canonical_attachment_id(client: TestClient, app_db: Session) -> None:
    """An uppercase client-minted id is a 422, not a second row for the same UUID."""
    fam = _family(app_db)
    login_as(client, app_db, fam.mary)

    response = client.post(
        f"/api/entries/{fam.entry_id}/attachments",
        files={"file": ("photo.jpg", JPEG_1KiB, "image/jpeg")},
        data={"attachment_id": new_id().upper()},
    )

    assert response.status_code == 422
    assert app_db.scalars(select(Attachment)).first() is None


def test_upload_stores_sniffed_type_not_declared(client: TestClient, app_db: Session) -> None:
    """Upload PNG with declared content-type of JPEG stores the sniffed PNG type."""
    fam = _family(app_db)
    login_as(client, app_db, fam.mary)

    response = client.post(
        f"/api/entries/{fam.entry_id}/attachments",
        files={"file": ("photo.jpg", PNG_32B, "image/jpeg")},
    )

    assert response.status_code == 201
    body = response.json()
    assert body["mime"] == "image/png"
    assert body["original_filename"] == "photo.jpg"


def test_upload_rejects_unsupported_type(client: TestClient, app_db: Session) -> None:
    """Upload HTML bytes is rejected with 415."""
    fam = _family(app_db)
    login_as(client, app_db, fam.mary)

    response = client.post(
        f"/api/entries/{fam.entry_id}/attachments",
        files={"file": ("index.html", HTML_BYTES, "text/html")},
    )

    assert response.status_code == 415
    assert "photos and voice" in response.json()["detail"].lower()


def test_upload_rejects_oversize_via_middleware(
    client: TestClient, app_db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Upload oversized file with declared Content-Length is rejected by middleware."""
    monkeypatch.setenv("EVERTOLD_MAX_ATTACHMENT_BYTES", "2048")
    get_settings.cache_clear()
    try:
        fam = _family(app_db)
        login_as(client, app_db, fam.mary)

        large_jpeg = JPEG_MAGIC + b"\x00" * 4096

        response = client.post(
            f"/api/entries/{fam.entry_id}/attachments",
            files={"file": ("large.jpg", large_jpeg, "image/jpeg")},
        )

        assert response.status_code == 413

        # Verify no row or blob created
        attachments = app_db.execute(select(Attachment)).scalars().all()
        assert len(attachments) == 0
        incoming = get_settings().attachment_root / blobs.INCOMING_DIRNAME
        if incoming.exists():
            assert len(list(incoming.iterdir())) == 0
    finally:
        get_settings.cache_clear()


def _multipart_body(boundary: str, field_name: str, filename: str, payload: bytes) -> bytes:
    """Hand-build a one-file multipart/form-data body.

    Needed (rather than httpx's `files=`) for the streaming-guard test below: `files=`
    always computes the whole body up front and sends it with a declared `Content-Length`,
    which is exactly the enforcement path a *different* test already covers.
    """
    return (
        (
            f'--{boundary}\r\nContent-Disposition: form-data; name="{field_name}"; '
            f'filename="{filename}"\r\nContent-Type: image/jpeg\r\n\r\n'
        ).encode()
        + payload
        + f"\r\n--{boundary}--\r\n".encode()
    )


def test_upload_rejects_oversize_when_streamed(
    client: TestClient, app_db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Upload oversized file with no declared Content-Length trips the streaming guard.

    A hand-built multipart body, sent as a generator so httpx transmits it chunked with no
    `Content-Length` header at all: the declared-length check in `BodyLimitMiddleware` never
    sees a length to compare, so only the streaming check (counting bytes as `receive()`
    messages arrive while FastAPI parses the multipart body) can catch this one. The body
    must be genuine multipart -- an arbitrary raw stream never reaches the streaming guard
    at all, because FastAPI's dependency resolution rejects a non-multipart Content-Type
    with its own 422 before ever calling `receive()`. The client must also be authenticated:
    an anonymous request is rejected by the auth dependency (401) before the body is read.
    """
    monkeypatch.setenv("EVERTOLD_MAX_ATTACHMENT_BYTES", "2048")
    get_settings.cache_clear()
    try:
        fam = _family(app_db)
        login_as(client, app_db, fam.mary)

        boundary = "boundary-oversize-stream"
        body = _multipart_body(boundary, "file", "huge.jpg", JPEG_MAGIC + b"\x00" * 4096)

        def chunked() -> object:
            # Splitting into pieces is incidental; what matters is that `content` is a
            # generator, which is what makes httpx omit Content-Length entirely.
            for i in range(0, len(body), 512):
                yield body[i : i + 512]

        response = client.post(
            f"/api/entries/{fam.entry_id}/attachments",
            content=chunked(),
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        )

        assert response.status_code == 413

        # Verify no row or blob created
        attachments = app_db.execute(select(Attachment)).scalars().all()
        assert len(attachments) == 0
    finally:
        get_settings.cache_clear()


def test_upload_requires_journaler(client: TestClient, app_db: Session) -> None:
    """A viewer cannot upload attachments."""
    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)

    response = client.post(
        f"/api/entries/{fam.entry_id}/attachments",
        files={"file": ("photo.jpg", JPEG_1KiB, "image/jpeg")},
    )

    assert response.status_code == 403

    # Verify no row created
    attachments = app_db.execute(select(Attachment)).scalars().all()
    assert len(attachments) == 0


def test_upload_rate_limited(
    client: TestClient, app_db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Second upload within rate limit window is rejected with 429."""
    monkeypatch.setenv("EVERTOLD_ATTACHMENT_UPLOADS_PER_HOUR", "1")
    get_settings.cache_clear()
    try:
        fam = _family(app_db)
        login_as(client, app_db, fam.mary)

        # First upload
        response1 = client.post(
            f"/api/entries/{fam.entry_id}/attachments",
            files={"file": ("photo.jpg", JPEG_1KiB, "image/jpeg")},
        )
        assert response1.status_code == 201

        # Second upload should be rate-limited
        response2 = client.post(
            f"/api/entries/{fam.entry_id}/attachments",
            files={"file": ("photo2.jpg", JPEG_1KiB, "image/jpeg")},
        )
        assert response2.status_code == 429
        assert "too many attempts" in response2.json()["detail"].lower()
    finally:
        get_settings.cache_clear()


# --- Blob serving tests ----


def test_blob_served_to_journaler(client: TestClient, app_db: Session) -> None:
    """Journaler can fetch the blob with correct headers."""
    fam = _family(app_db)
    login_as(client, app_db, fam.mary)

    # Upload
    upload_response = client.post(
        f"/api/entries/{fam.entry_id}/attachments",
        files={"file": ("photo.jpg", JPEG_1KiB, "image/jpeg")},
    )
    assert upload_response.status_code == 201
    attachment_id = upload_response.json()["id"]
    sha256 = upload_response.json()["sha256"]

    # Fetch blob
    response = client.get(f"/api/attachments/{attachment_id}/blob")

    assert response.status_code == 200
    assert response.content == JPEG_1KiB
    assert response.headers["Content-Type"] == "image/jpeg"
    assert response.headers["ETag"] == f'"{sha256}"'
    assert "private" in response.headers["Cache-Control"]
    assert "immutable" in response.headers["Cache-Control"]
    assert "max-age=31536000" in response.headers["Cache-Control"]


def test_blob_supports_range(client: TestClient, app_db: Session) -> None:
    """Range request returns 206 with partial content."""
    fam = _family(app_db)
    login_as(client, app_db, fam.mary)

    upload_response = client.post(
        f"/api/entries/{fam.entry_id}/attachments",
        files={"file": ("photo.jpg", JPEG_1KiB, "image/jpeg")},
    )
    attachment_id = upload_response.json()["id"]

    response = client.get(
        f"/api/attachments/{attachment_id}/blob",
        headers={"Range": "bytes=0-9"},
    )

    assert response.status_code == 206
    assert len(response.content) == 10
    assert response.content == JPEG_1KiB[:10]
    assert "Content-Range" in response.headers


def test_blob_returns_304_for_matching_etag(client: TestClient, app_db: Session) -> None:
    """A matching If-None-Match gets a 304 with an empty body.

    Starlette's `FileResponse` (1.3.1) only implements `Range`/`If-Range` conditional
    handling, not `If-None-Match` -- the route answers this one by hand, so this test
    pins that behavior rather than Starlette's.
    """
    fam = _family(app_db)
    login_as(client, app_db, fam.mary)

    upload_response = client.post(
        f"/api/entries/{fam.entry_id}/attachments",
        files={"file": ("photo.jpg", JPEG_1KiB, "image/jpeg")},
    )
    attachment_id = upload_response.json()["id"]
    sha256 = upload_response.json()["sha256"]

    # Fetch to verify ETag is set
    response = client.get(f"/api/attachments/{attachment_id}/blob")
    assert response.status_code == 200
    assert response.headers["ETag"] == f'"{sha256}"'

    response2 = client.get(
        f"/api/attachments/{attachment_id}/blob",
        headers={"If-None-Match": f'"{sha256}"'},
    )
    assert response2.status_code == 304
    assert len(response2.content) == 0


def test_blob_content_disposition_ignores_original_filename(
    client: TestClient, app_db: Session
) -> None:
    """Content-Disposition uses attachment ID, not original filename."""
    fam = _family(app_db)
    login_as(client, app_db, fam.mary)

    upload_response = client.post(
        f"/api/entries/{fam.entry_id}/attachments",
        files={"file": ('ev"il\n.jpg', JPEG_1KiB, "image/jpeg")},
    )
    attachment_id = upload_response.json()["id"]

    response = client.get(f"/api/attachments/{attachment_id}/blob")

    assert response.status_code == 200
    disposition = response.headers["Content-Disposition"]
    assert f"{attachment_id}.jpg" in disposition
    # No quote or newline from original filename should appear
    assert '"' not in disposition or f'"{attachment_id}' in disposition
    assert "\n" not in disposition


def test_blob_refused_to_stranger(client: TestClient, app_db: Session) -> None:
    """Stranger cannot fetch blob (404, not 403)."""
    fam = _family(app_db)
    login_as(client, app_db, fam.mary)

    upload_response = client.post(
        f"/api/entries/{fam.entry_id}/attachments",
        files={"file": ("photo.jpg", JPEG_1KiB, "image/jpeg")},
    )
    attachment_id = upload_response.json()["id"]

    login_as(client, app_db, fam.eve)
    response = client.get(f"/api/attachments/{attachment_id}/blob")

    assert response.status_code == 404
    assert attachment_id not in response.text


def test_blob_refused_after_grant_revoked(client: TestClient, app_db: Session) -> None:
    """After grant revoked, viewer cannot fetch blob."""
    fam = _family(app_db)
    login_as(client, app_db, fam.mary)

    upload_response = client.post(
        f"/api/entries/{fam.entry_id}/attachments",
        files={"file": ("photo.jpg", JPEG_1KiB, "image/jpeg")},
    )
    attachment_id = upload_response.json()["id"]

    # Viewer can fetch before revocation
    login_as(client, app_db, fam.ruth)
    response = client.get(f"/api/attachments/{attachment_id}/blob")
    assert response.status_code == 200

    # Revoke grant
    grant = app_db.execute(
        select(Grant).where((Grant.journal_id == fam.journal_id) & (Grant.person_id == fam.ruth.id))
    ).scalar_one()
    app_db.delete(grant)
    app_db.commit()

    # Viewer cannot fetch after revocation
    response = client.get(f"/api/attachments/{attachment_id}/blob")
    assert response.status_code == 404


def test_blob_refused_on_private_entry_to_viewer(client: TestClient, app_db: Session) -> None:
    """Viewer cannot fetch blob from private entry."""
    mary = make_person(app_db, name="Mary")
    ruth = make_person(app_db, name="Ruth")
    journal = make_journal(app_db, mary)
    make_grant(app_db, journal, ruth, role=GrantRole.viewer)
    entry = make_entry(app_db, journal, status=EntryStatus.published, visibility=Visibility.private)

    login_as(client, app_db, mary)
    upload_response = client.post(
        f"/api/entries/{entry.id}/attachments",
        files={"file": ("photo.jpg", JPEG_1KiB, "image/jpeg")},
    )
    attachment_id = upload_response.json()["id"]

    # Journaler can fetch
    response = client.get(f"/api/attachments/{attachment_id}/blob")
    assert response.status_code == 200

    # Viewer cannot fetch
    login_as(client, app_db, ruth)
    response = client.get(f"/api/attachments/{attachment_id}/blob")
    assert response.status_code == 404


def test_blob_of_trashed_attachment_journaler_only(client: TestClient, app_db: Session) -> None:
    """Trashed attachment is still visible to journaler but not to viewer."""
    fam = _family(app_db)
    login_as(client, app_db, fam.mary)

    upload_response = client.post(
        f"/api/entries/{fam.entry_id}/attachments",
        files={"file": ("photo.jpg", JPEG_1KiB, "image/jpeg")},
    )
    attachment_id = upload_response.json()["id"]

    # Trash the attachment
    trash_response = client.post(f"/api/attachments/{attachment_id}/trash")
    assert trash_response.status_code == 200

    # Journaler can still fetch
    response = client.get(f"/api/attachments/{attachment_id}/blob")
    assert response.status_code == 200

    # Viewer cannot fetch
    login_as(client, app_db, fam.ruth)
    response = client.get(f"/api/attachments/{attachment_id}/blob")
    assert response.status_code == 404


def test_blob_404_when_file_missing(client: TestClient, app_db: Session, caplog) -> None:
    """Missing blob file returns 404 with error log."""
    fam = _family(app_db)
    login_as(client, app_db, fam.mary)

    upload_response = client.post(
        f"/api/entries/{fam.entry_id}/attachments",
        files={"file": ("photo.jpg", JPEG_1KiB, "image/jpeg")},
    )
    attachment_id = upload_response.json()["id"]
    sha256 = upload_response.json()["sha256"]

    # Delete the blob file
    blob_path = blobs.resolve(get_settings().attachment_root, sha256)
    blob_path.unlink()

    # Try to fetch
    with caplog.at_level(logging.ERROR):
        response = client.get(f"/api/attachments/{attachment_id}/blob")

    assert response.status_code == 404
    assert sha256 in caplog.text


def test_blob_rejects_anonymous(client: TestClient, app_db: Session) -> None:
    """Anonymous user cannot fetch blob (no session cookie)."""
    fam = _family(app_db)
    login_as(client, app_db, fam.mary)

    upload_response = client.post(
        f"/api/entries/{fam.entry_id}/attachments",
        files={"file": ("photo.jpg", JPEG_1KiB, "image/jpeg")},
    )
    attachment_id = upload_response.json()["id"]

    # Clear session cookie
    client.cookies.clear()

    response = client.get(f"/api/attachments/{attachment_id}/blob")
    assert response.status_code in (401, 403)


# --- Trash and restore tests ----


def test_trash_and_restore_round_trip(client: TestClient, app_db: Session) -> None:
    """Trash hides attachment from entry's list, restore shows it."""
    fam = _family(app_db)
    login_as(client, app_db, fam.mary)

    upload_response = client.post(
        f"/api/entries/{fam.entry_id}/attachments",
        files={"file": ("photo.jpg", JPEG_1KiB, "image/jpeg")},
    )
    attachment_id = upload_response.json()["id"]

    # Check it appears in entry
    entry_response = client.get(f"/api/entries/{fam.entry_id}")
    assert entry_response.status_code == 200
    attachments_before = entry_response.json()["attachments"]
    assert any(a["id"] == attachment_id for a in attachments_before)

    # Trash it
    trash_response = client.post(f"/api/attachments/{attachment_id}/trash")
    assert trash_response.status_code == 200

    # Check it no longer appears in entry
    entry_response = client.get(f"/api/entries/{fam.entry_id}")
    attachments_trashed = entry_response.json()["attachments"]
    assert not any(a["id"] == attachment_id for a in attachments_trashed)

    # Restore it
    restore_response = client.post(f"/api/attachments/{attachment_id}/restore")
    assert restore_response.status_code == 200

    # Check it appears again
    entry_response = client.get(f"/api/entries/{fam.entry_id}")
    attachments_restored = entry_response.json()["attachments"]
    assert any(a["id"] == attachment_id for a in attachments_restored)


# --- Caption tests ----


def test_caption_edit(client: TestClient, app_db: Session) -> None:
    """Caption can be set and cleared via PUT."""
    fam = _family(app_db)
    login_as(client, app_db, fam.mary)

    upload_response = client.post(
        f"/api/entries/{fam.entry_id}/attachments",
        files={"file": ("photo.jpg", JPEG_1KiB, "image/jpeg")},
    )
    attachment_id = upload_response.json()["id"]

    # Set caption
    response1 = client.put(
        f"/api/attachments/{attachment_id}/caption",
        json={"caption": "A lovely photo"},
    )
    assert response1.status_code == 200
    assert response1.json()["caption"] == "A lovely photo"

    # Clear caption
    response2 = client.put(
        f"/api/attachments/{attachment_id}/caption",
        json={"caption": None},
    )
    assert response2.status_code == 200
    assert response2.json()["caption"] is None


# --- Body limit tests ----


def test_entry_body_limit_unchanged(client: TestClient, app_db: Session) -> None:
    """Entry PATCH still has the original body size limit, not the attachment limit."""
    fam = _family(app_db)
    login_as(client, app_db, fam.mary)

    # Try to PATCH entry with oversized body
    large_body = "x" * 2_000_000
    response = client.patch(
        f"/api/entries/{fam.entry_id}",
        json={"body": large_body},
    )

    # Should be rejected by the original max_request_bytes limit, not attachment limit
    assert response.status_code == 413


# --- Upload: visibility/state boundaries on the target entry ----


def test_upload_to_nonexistent_entry_returns_404(client: TestClient, app_db: Session) -> None:
    """Uploading against an entry id that does not exist is a 404, not a 500 or 403."""
    fam = _family(app_db)
    login_as(client, app_db, fam.mary)

    response = client.post(
        "/api/entries/not-a-real-entry-id/attachments",
        files={"file": ("photo.jpg", JPEG_1KiB, "image/jpeg")},
    )

    assert response.status_code == 404


def test_upload_by_stranger_returns_404_not_403(client: TestClient, app_db: Session) -> None:
    """A person with no grant at all gets 404 (entry invisible), never 403.

    `eve` has no grant and no share on this journal, so `_get_visible_entry` never gets far
    enough to distinguish "wrong role" from "does not exist" -- unlike `ruth` (a granted
    viewer), who gets 403 in `test_upload_requires_journaler` because she can see the entry
    but may not write it. Conflating the two for eve would let a stranger learn a real entry
    id exists just by trying to write to it.
    """
    fam = _family(app_db)
    login_as(client, app_db, fam.eve)

    response = client.post(
        f"/api/entries/{fam.entry_id}/attachments",
        files={"file": ("photo.jpg", JPEG_1KiB, "image/jpeg")},
    )

    assert response.status_code == 404
    attachments = app_db.execute(select(Attachment)).scalars().all()
    assert len(attachments) == 0


def test_upload_to_trashed_entry_returns_409(client: TestClient, app_db: Session) -> None:
    """The entry's own trash guard is inherited: a trashed entry refuses new attachments."""
    fam = _family(app_db)
    login_as(client, app_db, fam.mary)

    trash_response = client.post(f"/api/entries/{fam.entry_id}/trash")
    assert trash_response.status_code == 200

    response = client.post(
        f"/api/entries/{fam.entry_id}/attachments",
        files={"file": ("photo.jpg", JPEG_1KiB, "image/jpeg")},
    )

    assert response.status_code == 409
    attachments = app_db.execute(select(Attachment)).scalars().all()
    assert len(attachments) == 0


def test_upload_enforces_per_entry_cap_via_api(client: TestClient, app_db: Session) -> None:
    """The 24-file-per-entry ceiling bites through the HTTP layer with a 409, not just at
    the service layer (`test_attachment_service.py` proves the service-side raise; this
    proves the router maps it correctly end to end)."""
    fam = _family(app_db)
    login_as(client, app_db, fam.mary)

    for i in range(24):
        response = client.post(
            f"/api/entries/{fam.entry_id}/attachments",
            files={"file": (f"photo{i}.jpg", JPEG_MAGIC + bytes([i]), "image/jpeg")},
        )
        assert response.status_code == 201, f"upload {i} should succeed at the cap boundary"

    response = client.post(
        f"/api/entries/{fam.entry_id}/attachments",
        files={"file": ("one-too-many.jpg", JPEG_MAGIC + b"\xff", "image/jpeg")},
    )
    assert response.status_code == 409

    attachments = (
        app_db.execute(select(Attachment).where(Attachment.entry_id == fam.entry_id))
        .scalars()
        .all()
    )
    assert len(attachments) == 24


# --- Upload: multipart/body boundary cases ----


def test_upload_zero_byte_file_rejected_as_unsupported(client: TestClient, app_db: Session) -> None:
    """A zero-byte file has no magic bytes to sniff, so it is refused as unsupported media
    (415) rather than reaching `blobs.put_stream`'s separate "that file is empty" case."""
    fam = _family(app_db)
    login_as(client, app_db, fam.mary)

    response = client.post(
        f"/api/entries/{fam.entry_id}/attachments",
        files={"file": ("empty.jpg", b"", "image/jpeg")},
    )

    assert response.status_code == 415
    attachments = app_db.execute(select(Attachment)).scalars().all()
    assert len(attachments) == 0


def test_upload_with_empty_filename_stores_none(client: TestClient, app_db: Session) -> None:
    """An empty declared filename (a real browser sends `filename=""` for some multipart
    edge cases, e.g. a programmatically-constructed `File`) becomes `None`, not an empty
    string, on the row.

    Built by hand rather than via `files=`: httpx's own multipart encoder treats a
    falsy/empty filename as "this is a plain form field, not a file part" and sends it
    without a `filename` attribute at all, which FastAPI then rejects with a 422 ("Expected
    UploadFile, received: str") before the route or the filename-stripping logic in
    `add_attachment` is ever reached. That 422 is httpx's own multipart-building choice, not
    server behavior -- a hand-built body with an explicit empty `filename=""` is what a
    browser's own multipart encoder actually produces.
    """
    fam = _family(app_db)
    login_as(client, app_db, fam.mary)

    boundary = "boundary-empty-filename"
    body = _multipart_body(boundary, "file", "", JPEG_1KiB)

    response = client.post(
        f"/api/entries/{fam.entry_id}/attachments",
        content=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )

    assert response.status_code == 201
    assert response.json()["original_filename"] is None


def test_upload_missing_file_field_returns_422(client: TestClient, app_db: Session) -> None:
    """A multipart body with no `file` part at all is a 422 from FastAPI's own dependency
    resolution, not a 500 -- the route body never runs."""
    fam = _family(app_db)
    login_as(client, app_db, fam.mary)

    response = client.post(
        f"/api/entries/{fam.entry_id}/attachments",
        data={"caption": "no file here"},
    )

    assert response.status_code == 422
    attachments = app_db.execute(select(Attachment)).scalars().all()
    assert len(attachments) == 0


def test_upload_at_declared_max_bytes_is_rejected_by_multipart_overhead(
    client: TestClient, app_db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A file whose own byte count exactly equals `max_attachment_bytes` still gets a 413.

    `BodyLimitMiddleware` compares the *whole request's* declared Content-Length against the
    ceiling, and multipart framing (boundary markers, the part's own headers) always adds a
    few hundred bytes on top of the file payload. So `EVERTOLD_MAX_ATTACHMENT_BYTES` is not
    actually reachable as a file size over this route -- the true usable ceiling is a bit
    lower, and by an amount that depends on the filename and any other form fields sent
    alongside. A client that reads the setting literally and uploads a file of exactly that
    size gets an opaque 413 for a file that was, by the documented number, allowed.
    """
    monkeypatch.setenv("EVERTOLD_MAX_ATTACHMENT_BYTES", "4096")
    get_settings.cache_clear()
    try:
        fam = _family(app_db)
        login_as(client, app_db, fam.mary)

        exactly_at_limit = JPEG_MAGIC + b"\x00" * (4096 - len(JPEG_MAGIC))
        response = client.post(
            f"/api/entries/{fam.entry_id}/attachments",
            files={"file": ("at-limit.jpg", exactly_at_limit, "image/jpeg")},
        )
        assert response.status_code == 413

        # Comfortably clear of the multipart overhead, the same file size class succeeds --
        # confirming the ceiling itself is fine, only the boundary value is unreachable.
        safely_under = JPEG_MAGIC + b"\x00" * (4096 - 1024 - len(JPEG_MAGIC))
        response2 = client.post(
            f"/api/entries/{fam.entry_id}/attachments",
            files={"file": ("under-limit.jpg", safely_under, "image/jpeg")},
        )
        assert response2.status_code == 201
    finally:
        get_settings.cache_clear()


def test_upload_caption_form_field_enforces_2000_char_cap(
    client: TestClient, app_db: Session
) -> None:
    """The upload route's `caption` form field is capped at 2000 characters, matching
    `AttachmentCaptionIn.caption`'s cap on the PUT edit route (both match the column
    width) -- an upload cannot seed a caption longer than any edit could ever produce.
    """
    fam = _family(app_db)
    login_as(client, app_db, fam.mary)

    long_caption = "x" * 5000
    response = client.post(
        f"/api/entries/{fam.entry_id}/attachments",
        files={"file": ("photo.jpg", JPEG_1KiB, "image/jpeg")},
        data={"caption": long_caption},
    )

    assert response.status_code == 422

    # No row or blob created -- rejected before the service ever ran.
    attachments = app_db.execute(select(Attachment)).scalars().all()
    assert len(attachments) == 0


def test_upload_caption_form_field_accepts_exactly_2000_chars(
    client: TestClient, app_db: Session
) -> None:
    """The boundary itself: exactly 2000 characters is still accepted."""
    fam = _family(app_db)
    login_as(client, app_db, fam.mary)

    caption_at_limit = "x" * 2000
    response = client.post(
        f"/api/entries/{fam.entry_id}/attachments",
        files={"file": ("photo.jpg", JPEG_1KiB, "image/jpeg")},
        data={"caption": caption_at_limit},
    )

    assert response.status_code == 201
    assert response.json()["caption"] == caption_at_limit


def test_upload_rate_limit_allows_exactly_max_attempts(
    client: TestClient, app_db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With a 2-per-window limit, both of the first two uploads succeed and only the third
    is blocked -- pins the limiter's boundary as inclusive of `max_attempts`, not exclusive."""
    monkeypatch.setenv("EVERTOLD_ATTACHMENT_UPLOADS_PER_HOUR", "2")
    get_settings.cache_clear()
    try:
        fam = _family(app_db)
        login_as(client, app_db, fam.mary)

        for i in range(2):
            response = client.post(
                f"/api/entries/{fam.entry_id}/attachments",
                files={"file": (f"photo{i}.jpg", JPEG_MAGIC + bytes([i]), "image/jpeg")},
            )
            assert response.status_code == 201

        response = client.post(
            f"/api/entries/{fam.entry_id}/attachments",
            files={"file": ("photo3.jpg", JPEG_MAGIC + b"\x03", "image/jpeg")},
        )
        assert response.status_code == 429
    finally:
        get_settings.cache_clear()


# --- Caption: schema boundary and not-found cases ----


def test_caption_over_2000_chars_returns_422(client: TestClient, app_db: Session) -> None:
    """A PUT caption over 2000 characters is rejected by the schema before the service
    ever runs, matching the column width `models/attachment.py::Attachment.caption` declares."""
    fam = _family(app_db)
    login_as(client, app_db, fam.mary)

    upload_response = client.post(
        f"/api/entries/{fam.entry_id}/attachments",
        files={"file": ("photo.jpg", JPEG_1KiB, "image/jpeg")},
    )
    attachment_id = upload_response.json()["id"]

    response = client.put(
        f"/api/attachments/{attachment_id}/caption",
        json={"caption": "x" * 2001},
    )

    assert response.status_code == 422


def test_caption_at_exactly_2000_chars_succeeds(client: TestClient, app_db: Session) -> None:
    """2000 characters exactly is the boundary's allowed side."""
    fam = _family(app_db)
    login_as(client, app_db, fam.mary)

    upload_response = client.post(
        f"/api/entries/{fam.entry_id}/attachments",
        files={"file": ("photo.jpg", JPEG_1KiB, "image/jpeg")},
    )
    attachment_id = upload_response.json()["id"]

    caption = "x" * 2000
    response = client.put(
        f"/api/attachments/{attachment_id}/caption",
        json={"caption": caption},
    )

    assert response.status_code == 200
    assert response.json()["caption"] == caption


def test_caption_nonexistent_attachment_returns_404(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    login_as(client, app_db, fam.mary)

    response = client.put(
        "/api/attachments/not-a-real-id/caption",
        json={"caption": "hello"},
    )

    assert response.status_code == 404


# --- Trash/restore: not-found and idempotency at the API layer ----


def test_trash_nonexistent_attachment_returns_404(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    login_as(client, app_db, fam.mary)

    response = client.post("/api/attachments/not-a-real-id/trash")

    assert response.status_code == 404


def test_restore_nonexistent_attachment_returns_404(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    login_as(client, app_db, fam.mary)

    response = client.post("/api/attachments/not-a-real-id/restore")

    assert response.status_code == 404


def test_trash_twice_is_idempotent_via_api(client: TestClient, app_db: Session) -> None:
    """A second trash call on an already-trashed attachment is still a 200, not a 409/404."""
    fam = _family(app_db)
    login_as(client, app_db, fam.mary)

    upload_response = client.post(
        f"/api/entries/{fam.entry_id}/attachments",
        files={"file": ("photo.jpg", JPEG_1KiB, "image/jpeg")},
    )
    attachment_id = upload_response.json()["id"]

    first = client.post(f"/api/attachments/{attachment_id}/trash")
    second = client.post(f"/api/attachments/{attachment_id}/trash")

    assert first.status_code == 200
    assert second.status_code == 200


def test_restore_not_trashed_is_a_noop_via_api(client: TestClient, app_db: Session) -> None:
    """Restoring an attachment that was never trashed is a harmless 200, unchanged."""
    fam = _family(app_db)
    login_as(client, app_db, fam.mary)

    upload_response = client.post(
        f"/api/entries/{fam.entry_id}/attachments",
        files={"file": ("photo.jpg", JPEG_1KiB, "image/jpeg")},
    )
    attachment_id = upload_response.json()["id"]

    response = client.post(f"/api/attachments/{attachment_id}/restore")

    assert response.status_code == 200
    assert response.json()["id"] == attachment_id


def test_restore_with_missing_blob_returns_404_via_api(client: TestClient, app_db: Session) -> None:
    """The service's `BlobMissingError` -> `NotFoundError` refusal to restore a trashed
    attachment whose file is gone from disk is proven end to end through the router, not
    just at the service layer
    (`test_attachment_service.py::test_restore_attachment_refuses_when_blob_is_missing`)."""
    fam = _family(app_db)
    login_as(client, app_db, fam.mary)

    upload_response = client.post(
        f"/api/entries/{fam.entry_id}/attachments",
        files={"file": ("photo.jpg", JPEG_1KiB, "image/jpeg")},
    )
    attachment_id = upload_response.json()["id"]
    sha256 = upload_response.json()["sha256"]

    trash_response = client.post(f"/api/attachments/{attachment_id}/trash")
    assert trash_response.status_code == 200

    blob_path = blobs.resolve(get_settings().attachment_root, sha256)
    blob_path.unlink()

    response = client.post(f"/api/attachments/{attachment_id}/restore")

    assert response.status_code == 404


# --- Blob route: malformed id and conditional-request edge cases ----


def test_blob_with_malformed_id_returns_404(client: TestClient, app_db: Session) -> None:
    """A syntactically-bogus attachment id is a clean 404, not a crash."""
    fam = _family(app_db)
    login_as(client, app_db, fam.mary)

    response = client.get("/api/attachments/not-a-real-id/blob")

    assert response.status_code == 404


def test_blob_if_none_match_mismatch_returns_full_body(client: TestClient, app_db: Session) -> None:
    """A non-matching If-None-Match is a normal 200, never accidentally treated as a match."""
    fam = _family(app_db)
    login_as(client, app_db, fam.mary)

    upload_response = client.post(
        f"/api/entries/{fam.entry_id}/attachments",
        files={"file": ("photo.jpg", JPEG_1KiB, "image/jpeg")},
    )
    attachment_id = upload_response.json()["id"]

    response = client.get(
        f"/api/attachments/{attachment_id}/blob",
        headers={"If-None-Match": '"not-the-right-hash"'},
    )

    assert response.status_code == 200
    assert response.content == JPEG_1KiB


def test_blob_if_none_match_wildcard_not_honored(client: TestClient, app_db: Session) -> None:
    """`If-None-Match: *` should match any existing representation per RFC 9110 -- real
    clients rarely send it on a plain GET, but the hand-rolled comparison here is a literal
    string-equality check against the quoted sha256, so `*` never matches and the route
    serves a full 200 instead of the spec-correct 304. Documents current behavior; not
    exercised anywhere else in this file."""
    fam = _family(app_db)
    login_as(client, app_db, fam.mary)

    upload_response = client.post(
        f"/api/entries/{fam.entry_id}/attachments",
        files={"file": ("photo.jpg", JPEG_1KiB, "image/jpeg")},
    )
    attachment_id = upload_response.json()["id"]

    response = client.get(
        f"/api/attachments/{attachment_id}/blob",
        headers={"If-None-Match": "*"},
    )

    assert response.status_code == 200


def test_blob_if_none_match_comma_list_not_honored(client: TestClient, app_db: Session) -> None:
    """A comma-separated `If-None-Match` list containing the real ETag should match per
    RFC 9110, but the route's exact-string comparison only ever matches a single bare value,
    so a list is never recognised even when it contains the correct entry. Documents current
    behavior, distinct from `test_blob_if_none_match_wildcard_not_honored`."""
    fam = _family(app_db)
    login_as(client, app_db, fam.mary)

    upload_response = client.post(
        f"/api/entries/{fam.entry_id}/attachments",
        files={"file": ("photo.jpg", JPEG_1KiB, "image/jpeg")},
    )
    attachment_id = upload_response.json()["id"]
    sha256 = upload_response.json()["sha256"]

    response = client.get(
        f"/api/attachments/{attachment_id}/blob",
        headers={"If-None-Match": f'"other-etag", "{sha256}"'},
    )

    assert response.status_code == 200


def _upload_jpeg(client: TestClient, entry_id: str) -> tuple[str, str]:
    response = client.post(
        f"/api/entries/{entry_id}/attachments",
        files={"file": ("photo.jpg", JPEG_1KiB, "image/jpeg")},
    )
    assert response.status_code == 201
    return response.json()["id"], response.json()["sha256"]


def test_blob_response_carries_sandbox_csp(client: TestClient, app_db: Session) -> None:
    """The blob route sets its own enforced, sandboxed CSP (BACKLOG #28)."""
    fam = _family(app_db)
    login_as(client, app_db, fam.mary)
    attachment_id, _ = _upload_jpeg(client, fam.entry_id)

    response = client.get(f"/api/attachments/{attachment_id}/blob")

    assert response.status_code == 200
    csp = response.headers["Content-Security-Policy"]
    assert "sandbox" in csp
    assert "default-src 'none'" in csp
    assert "frame-ancestors 'none'" in csp
    assert response.headers["Content-Type"] == "image/jpeg"
    assert response.headers["Content-Disposition"].startswith("inline")


def test_blob_with_unknown_mime_is_downloaded_not_rendered(
    client: TestClient, app_db: Session
) -> None:
    """A row whose stored mime is off the allowlist (imported before the fix) is an opaque
    download, never a rendered document."""
    fam = _family(app_db)
    login_as(client, app_db, fam.mary)
    attachment_id, _ = _upload_jpeg(client, fam.entry_id)
    app_db.execute(
        update(Attachment).where(Attachment.id == attachment_id).values(mime="text/html")
    )
    app_db.commit()

    response = client.get(f"/api/attachments/{attachment_id}/blob")

    assert response.status_code == 200
    assert response.headers["Content-Type"] == "application/octet-stream"
    assert response.headers["Content-Disposition"].startswith("attachment")
    assert "sandbox" in response.headers["Content-Security-Policy"]


def test_blob_304_carries_csp(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    login_as(client, app_db, fam.mary)
    attachment_id, sha256 = _upload_jpeg(client, fam.entry_id)

    response = client.get(
        f"/api/attachments/{attachment_id}/blob", headers={"If-None-Match": f'"{sha256}"'}
    )

    assert response.status_code == 304
    assert "sandbox" in response.headers["Content-Security-Policy"]


def test_blob_range_206_carries_csp(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    login_as(client, app_db, fam.mary)
    attachment_id, _ = _upload_jpeg(client, fam.entry_id)

    response = client.get(f"/api/attachments/{attachment_id}/blob", headers={"Range": "bytes=0-9"})

    assert response.status_code == 206
    assert "sandbox" in response.headers["Content-Security-Policy"]


# --- Transcript routes and client-minted ids ----

_WEBM = b"\x1a\x45\xdf\xa3" + b"voice" * 10


def _upload_audio(client: TestClient, entry_id: str, **data: str) -> dict:
    response = client.post(
        f"/api/entries/{entry_id}/attachments",
        files={"file": ("voice.webm", _WEBM, "audio/webm")},
        data=data,
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_upload_with_attachment_id_is_idempotent(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    login_as(client, app_db, fam.mary)
    attachment_id = new_id()

    first = _upload_audio(client, fam.entry_id, attachment_id=attachment_id, duration_ms="1500")
    second = _upload_audio(client, fam.entry_id, attachment_id=attachment_id, duration_ms="1500")

    assert first["id"] == second["id"] == attachment_id
    assert first["duration_ms"] == 1500
    rows = app_db.execute(select(Attachment).where(Attachment.entry_id == fam.entry_id)).all()
    assert len(rows) == 1


def test_put_transcript_journaler_only(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    login_as(client, app_db, fam.mary)
    attachment_id = _upload_audio(client, fam.entry_id)["id"]
    url = f"/api/attachments/{attachment_id}/transcript"

    login_as(client, app_db, fam.ruth)
    assert client.put(url, json={"transcript": "nope"}).status_code in (403, 404)

    login_as(client, app_db, fam.mary)
    response = client.put(url, json={"transcript": "In my own words."})
    assert response.status_code == 200
    assert response.json()["transcript"] == "In my own words."
    assert response.json()["transcript_source"] == "journaler"


def test_retry_when_off_409(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    login_as(client, app_db, fam.mary)
    attachment_id = _upload_audio(client, fam.entry_id)["id"]

    response = client.post(f"/api/attachments/{attachment_id}/transcribe")

    assert response.status_code == 409
    assert response.json()["detail"] == "Writing down recordings isn't turned on here."


def test_attachment_out_never_leaks_lease(
    client: TestClient, app_db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    token = "l" * 40
    monkeypatch.setenv("EVERTOLD_TRANSCRIBER_TOKEN", token)
    get_settings.cache_clear()
    try:
        fam = _family(app_db)
        login_as(client, app_db, fam.mary)
        _upload_audio(client, fam.entry_id)
        auth = {"Authorization": f"Bearer {token}"}
        claimed = client.post("/api/transcriber/claim", headers=auth)
        assert claimed.status_code == 200
        entry = client.get(f"/api/entries/{fam.entry_id}").json()
        [attachment] = entry["attachments"]
        assert not [key for key in attachment if "lease" in key]
        assert attachment["transcript_status"] == "pending"
    finally:
        get_settings.cache_clear()
