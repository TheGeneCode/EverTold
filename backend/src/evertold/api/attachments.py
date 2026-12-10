"""Attachment endpoints: upload, blob, caption, trash, restore. Thin wiring over the phase-2
service — every route here parses, calls `attachments/service.py`, and serializes."""

import logging
from collections.abc import Iterator
from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, Response
from sqlalchemy.orm import Session

from evertold.api.schemas import AttachmentCaptionIn, AttachmentOut, AttachmentTranscriptIn
from evertold.attachments import blobs, transcripts
from evertold.attachments import service as attachments_service
from evertold.attachments.mime import media_for_mime
from evertold.attachments.service import MAX_IMAGE_EDGE_PX
from evertold.auth.deps import CurrentPersonDep
from evertold.auth.ratelimit import RateLimit, limiter, session_bucket
from evertold.config import get_settings
from evertold.db import get_session
from evertold.journals.service import NotFoundError
from evertold.middleware.security_headers import ATTACHMENT_CSP

logger = logging.getLogger(__name__)

router = APIRouter()

SessionDep = Annotated[Session, Depends(get_session)]

_TOO_MANY_ATTEMPTS = "Too many attempts. Please wait a moment and try again."


def _enforce_upload_rate_limit(request: Request, current: CurrentPersonDep) -> None:
    """Same shape as `api/sync.py::_enforce_sync_rate_limit`, different bucket and window."""
    limit = RateLimit(
        max_attempts=get_settings().attachment_uploads_per_hour, window=timedelta(hours=1)
    )
    bucket = session_bucket(request, "attachment-upload", session_id=current.session.id)
    if not limiter.check(bucket, limit):
        logger.warning("Rate-limited an attachment upload")
        raise HTTPException(status_code=429, detail=_TOO_MANY_ATTEMPTS)


def _chunks(file: UploadFile) -> Iterator[bytes]:
    """Yield the upload in fixed-size pieces, synchronously.

    Reads `file.file` — the `SpooledTemporaryFile` Starlette has already received — rather
    than `await file.read()`. Two reasons, both deliberate:

    * An unbounded `read()` buffers the caller's whole body before this module can reject any
      of it, the same reasoning `api/imports.py::_read_upload` writes down. The middleware
      ceiling is a backstop for a body that never reaches a route; the real limit is
      `blobs.put_stream(max_bytes=...)` counting bytes as they go past.
    * `attachments/service.py::add_attachment` takes a plain `Iterable[bytes]`, because the
      domain layer has no business being async. Starlette has finished receiving the body by
      the time a route runs, so `file.file` is a local spool and reading it never waits on the
      network — there is nothing here to keep off the event loop that `def`-route threadpool
      execution does not already handle.
    """
    while chunk := file.file.read(blobs.CHUNK_BYTES):
        yield chunk


# A sync `def` route, like every other route in this app: FastAPI runs it in a threadpool, so
# the file read and the SQLAlchemy session share one worker thread and neither blocks the loop.
@router.post("/entries/{entry_id}/attachments", status_code=201)
def upload_attachment(
    entry_id: str,
    file: Annotated[UploadFile, File()],
    request: Request,
    current: CurrentPersonDep,
    db: SessionDep,
    # Matches AttachmentCaptionIn's max_length -- the column width -- so a caption set at
    # upload time is bound by the same rule as one set afterwards via the caption route.
    caption: Annotated[str | None, Form(max_length=2000)] = None,
    # Client-minted id: re-posting the same id (an outbox retry) is a success, not a duplicate.
    # Status stays 201 for both new and duplicate. Never gated on the feature switches: a
    # recording queued on a phone before the Steward flipped a switch must still arrive.
    attachment_id: Annotated[str | None, Form(max_length=36)] = None,
    duration_ms: Annotated[int | None, Form(ge=1, le=21_600_000)] = None,
    # Display-only pixel size of a photo (`attachments/service.py::photo_dimensions` decides
    # whether to keep it). Bounded here too so a nonsense value is a 422, not a silent drop.
    width: Annotated[int | None, Form(ge=1, le=MAX_IMAGE_EDGE_PX)] = None,
    height: Annotated[int | None, Form(ge=1, le=MAX_IMAGE_EDGE_PX)] = None,
) -> AttachmentOut:
    _enforce_upload_rate_limit(request, current)
    attachment = attachments_service.add_attachment(
        db,
        current.person.id,
        entry_id,
        _chunks(file),
        declared_filename=file.filename,
        caption=caption,
        attachment_id=attachment_id,
        duration_ms=duration_ms,
        width=width,
        height=height,
    )
    logger.info(
        "Attachment %s (%s, %d bytes) added to entry %s",
        attachment.id,
        attachment.mime,
        attachment.size_bytes,
        entry_id,
    )
    return AttachmentOut.model_validate(attachment)


@router.put("/attachments/{attachment_id}/caption")
def set_caption(
    attachment_id: str,
    payload: AttachmentCaptionIn,
    current: CurrentPersonDep,
    db: SessionDep,
) -> AttachmentOut:
    attachment = attachments_service.set_caption(
        db, current.person.id, attachment_id, payload.caption
    )
    return AttachmentOut.model_validate(attachment)


@router.put("/attachments/{attachment_id}/transcript")
def set_transcript(
    attachment_id: str,
    payload: AttachmentTranscriptIn,
    current: CurrentPersonDep,
    db: SessionDep,
) -> AttachmentOut:
    attachment = transcripts.set_transcript(
        db, current.person.id, attachment_id, payload.transcript
    )
    return AttachmentOut.model_validate(attachment)


@router.post("/attachments/{attachment_id}/transcribe")
def retry_transcription(
    attachment_id: str, current: CurrentPersonDep, db: SessionDep
) -> AttachmentOut:
    attachment = transcripts.retry(db, current.person.id, attachment_id)
    return AttachmentOut.model_validate(attachment)


@router.post("/attachments/{attachment_id}/trash")
def trash_attachment(
    attachment_id: str, current: CurrentPersonDep, db: SessionDep
) -> AttachmentOut:
    attachment = attachments_service.trash_attachment(db, current.person.id, attachment_id)
    return AttachmentOut.model_validate(attachment)


@router.post("/attachments/{attachment_id}/restore")
def restore_attachment(
    attachment_id: str, current: CurrentPersonDep, db: SessionDep
) -> AttachmentOut:
    attachment = attachments_service.restore_attachment(db, current.person.id, attachment_id)
    return AttachmentOut.model_validate(attachment)


@router.get("/attachments/{attachment_id}/blob")
def get_attachment_blob(
    attachment_id: str, request: Request, current: CurrentPersonDep, db: SessionDep
) -> Response:
    """The bytes, for a caller allowed to see the entry they hang off.

    Permission is `attachments/service.py::readable_attachment`, which composes
    `journals/service.py::_get_visible_entry` and therefore
    `journals/visibility.py::visible_entry_filter` — the single predicate every read path in
    this app goes through. Do not add a check here; add it there, or the export, search, sync
    and list paths will disagree with this one.

    `FileResponse` rather than reading the file: it streams in chunks, so a 30 MB recording
    never sits in memory, and Starlette answers `Range` requests from it with a 206 — which is
    what makes an `<audio>` element seekable at all. There is no `BackgroundTask` deleting
    anything afterwards, unlike `api/export.py`: this file is the family's, not a temp build.

    Headers, each load-bearing:

    * `media_type` is the **stored** mime, which `attachments/mime.py::sniff` derived from the
      file's own first bytes at upload time. The value a client declared is never stored and
      so can never be echoed — serving an attacker-chosen content type from your own origin is
      how an uploaded file becomes a script on your domain.
    * `ETag` is the sha256 in quotes. Content-addressing hands us a strong validator for free,
      so a repeat view is a 304 rather than a re-download over a family's DSL. Starlette's
      `FileResponse` (1.3.1) only implements `Range`/`If-Range`, not `If-None-Match`, so the
      304 is answered by hand below rather than left to it.
    * `Cache-Control: private, max-age=31536000, immutable`. `private` because these bytes are
      permission-gated and no shared cache may keep them; `immutable` is honest rather than
      optimistic, because the URL names a row whose `sha256` can never change — an edited
      photo is a new row with a new id. Set here rather than left to
      `middleware/security_headers.py`, whose API-path `no-store` is a `setdefault` and so
      steps aside for this one.
    * `Content-Disposition: inline` with a filename built from the attachment id and the
      media type's extension, NEVER from `original_filename`. That column holds whatever a
      device called the file, quotes and newlines included, and it is not going into a
      response header.

    `Content-Security-Policy` is `middleware/security_headers.py::ATTACHMENT_CSP` (sandboxed,
    `default-src 'none'`), enforced even when `EVERTOLD_CSP_REPORT_ONLY` is on — the
    middleware's report-only header is a different header name and does not replace this one.
    A stored mime not on the allowlist is served as an `application/octet-stream` download.

    `X-Content-Type-Options: nosniff` is deliberately absent: `SecurityHeadersMiddleware` is
    registered outermost in `main.py::create_app` and sets it on every `http.response.start`,
    this one included. `Content-Length` and `Last-Modified` are absent for a different reason —
    `FileResponse` sets both itself, and a hand-set length beside a 206 would be corrupt.
    """
    attachment = attachments_service.readable_attachment(db, current.person.id, attachment_id)
    try:
        path = blobs.resolve(attachments_service.attachment_root(), attachment.sha256)
    except blobs.BlobMissingError:
        # A row with no file means a database-only restore (Litestream replicates the SQLite
        # file and nothing else — docs/ops/BACKUPS.md). Logged at ERROR because it is an
        # operational fact a Steward needs, not a client mistake.
        logger.error(
            "Attachment %s has no blob on disk (sha256=%s). See attachments/integrity.py.",
            attachment.id,
            attachment.sha256,
        )
        raise NotFoundError("We couldn't find the file for that memory.") from None

    etag = f'"{attachment.sha256}"'
    shared_headers = {
        "ETag": etag,
        "Cache-Control": "private, max-age=31536000, immutable",
        "Content-Security-Policy": ATTACHMENT_CSP,
    }
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers=shared_headers)

    media = media_for_mime(attachment.mime)
    if media is None:
        # A row imported before the importer re-sniffed (BACKLOG #28), or hand-edited. Never
        # render a stored type that is not on the allowlist: download it as opaque bytes.
        logger.warning(
            "Attachment %s has non-allowlisted mime %r; serving as a download",
            attachment.id,
            attachment.mime,
        )
        return FileResponse(
            path,
            media_type="application/octet-stream",
            headers={
                **shared_headers,
                "Content-Disposition": f'attachment; filename="{attachment.id}.bin"',
            },
        )
    return FileResponse(
        path,
        media_type=media.mime,
        headers={
            **shared_headers,
            "Content-Disposition": f'inline; filename="{attachment.id}.{media.extension}"',
        },
    )
