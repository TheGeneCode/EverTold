"""The worker API: how a pull-based transcription worker claims, fetches and answers jobs.

This is a machine surface reachable through the public tunnel (a desktop worker comes in that
way), so `require_transcriber` *is* the feature's security boundary:

* **404 when transcription is off** (no host token, or the Steward's switch is off), decided
  before any credential is looked at — the surface does not exist, and a caller cannot learn
  whether a token would have worked.
* **One Bearer token**, `EVERTOLD_TRANSCRIBER_TOKEN`, compared in constant time over SHA-256
  digests (equal lengths, so `compare_digest` leaks neither content nor length).
* **Failed tokens count in a per-client bucket**, checked with `blocked` *before* comparing, so
  a client past its budget is refused without another guess being evaluated.
* **No person is ever resolved.** Nothing here declares `CurrentPersonDep`: a session cookie
  neither authenticates a worker nor is touched by one. There is no CSRF/origin middleware in
  this app (the `SameSite` session cookie is the whole CSRF story — `auth/sessions.py`), so a
  cookieless POST needs no exemption.

The lease is the fence (`attachments/transcripts.py`): blob, result and fail all go through
`leased_attachment`, whose `LeaseLostError` becomes a 409 via `main.py::_ERROR_MAP` — the
worker drops the job silently. Transcripts are memories: nothing here logs transcript text.
"""

import hmac
import logging
from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response
from sqlalchemy.orm import Session

from evertold.api.schemas import TranscriberFailIn, TranscriberJobOut, TranscriberResultIn
from evertold.attachments import blobs, transcriber_presence, transcripts
from evertold.attachments import service as attachments_service
from evertold.attachments.mime import media_for_mime
from evertold.auth.ratelimit import RateLimit, client_bucket, limiter
from evertold.auth.tokens import hash_token
from evertold.config import get_settings
from evertold.db import get_session
from evertold.features import transcription_enabled
from evertold.journals.service import NotFoundError
from evertold.middleware.security_headers import ATTACHMENT_CSP

logger = logging.getLogger(__name__)

SessionDep = Annotated[Session, Depends(get_session)]

_TOO_MANY_ATTEMPTS = "Too many attempts. Please wait a moment and try again."

#: Wrong tokens per client per hour before the client is refused outright. Generous for a
#: mis-typed `.env`, hopeless for guessing a 32+ character secret.
_AUTH_FAILURES = RateLimit(max_attempts=20, window=timedelta(hours=1))
#: Authenticated calls per client per hour: a backstop against a worker stuck in a hot loop,
#: comfortably above an idle poll every few seconds plus a fetch/answer per job.
_CALLS = RateLimit(max_attempts=2_000, window=timedelta(hours=1))

_LEASE_ID_LENGTH = 36


def require_transcriber(request: Request, db: SessionDep) -> None:
    """Admit the worker, or answer 404 (off) / 429 (throttled) / 401 (bad token)."""
    token = get_settings().transcriber_token
    # `token is None` first: it is what `transcription_enabled` checks anyway, and it narrows
    # the type and skips a database read on a host that runs no transcription.
    if token is None or not transcription_enabled(db):
        raise HTTPException(status_code=404)

    failures = client_bucket(request, "transcriber-auth")
    if limiter.blocked(failures, _AUTH_FAILURES):
        logger.warning("Refused a transcriber call from a client over its bad-token budget")
        raise HTTPException(status_code=429, detail=_TOO_MANY_ATTEMPTS)

    scheme, _, presented = request.headers.get("authorization", "").partition(" ")
    presented = presented.strip()
    # Digests on both sides: equal-length inputs, so the comparison time says nothing about
    # the token's length or how much of a guess matched.
    if not (
        scheme.lower() == "bearer"
        and presented
        and hmac.compare_digest(hash_token(presented), hash_token(token))
    ):
        limiter.record(failures, _AUTH_FAILURES)
        logger.warning("Refused a transcriber call with a missing or wrong token")
        raise HTTPException(status_code=401, headers={"WWW-Authenticate": "Bearer"})

    if not limiter.check(client_bucket(request, "transcriber"), _CALLS):
        logger.warning("Rate-limited a transcriber worker")
        raise HTTPException(status_code=429, detail=_TOO_MANY_ATTEMPTS)

    # Here rather than in `claim`: every route proves a worker is alive, and only a caller that
    # got past the token check may say so.
    transcriber_presence.record_contact(db)


# Router-level, not per-route: a route added later cannot forget the guard. FastAPI resolves
# router dependencies before the route's own parameters, so 404/401 win over a 422.
router = APIRouter(
    prefix="/transcriber",
    tags=["transcriber"],
    dependencies=[Depends(require_transcriber)],
)

LeaseIdQuery = Annotated[str, Query(min_length=_LEASE_ID_LENGTH, max_length=_LEASE_ID_LENGTH)]


@router.post(
    "/claim",
    response_model=TranscriberJobOut,
    responses={204: {"description": "Nothing is waiting to be written down."}},
)
def claim(db: SessionDep) -> TranscriberJobOut | Response:
    job = transcripts.claim_next(db)
    if job is None:
        return Response(status_code=204)
    return TranscriberJobOut(
        attachment_id=job.attachment_id,
        lease_id=job.lease_id,
        mime=job.mime,
        size_bytes=job.size_bytes,
        lease_expires_at=job.lease_expires_at,
    )


@router.get("/jobs/{attachment_id}/blob")
def get_job_blob(attachment_id: str, lease_id: LeaseIdQuery, db: SessionDep) -> Response:
    """The recording's bytes, for the worker holding its live lease only.

    Unlike `api/attachments.py::get_attachment_blob` this is a one-shot download, not a page
    resource: `no-store` (a worker must never be handed a cached copy after its lease is gone),
    `attachment` disposition, no ETag/304. The filename is built from the id and the media
    type's extension, NEVER `original_filename` (device-supplied; not going into a header).
    """
    attachment = transcripts.leased_attachment(db, attachment_id, lease_id)
    try:
        path = blobs.resolve(attachments_service.attachment_root(), attachment.sha256)
    except blobs.BlobMissingError:
        # Same integrity gap as the reader's blob route (database-only restore); the worker
        # answers a 404 with `fail`, so the job retires through the normal attempt budget.
        logger.error(
            "Attachment %s has no blob on disk (sha256=%s). See attachments/integrity.py.",
            attachment.id,
            attachment.sha256,
        )
        raise NotFoundError("We couldn't find the file for that memory.") from None

    media = media_for_mime(attachment.mime)
    if media is None:
        logger.warning(
            "Attachment %s has non-allowlisted mime %r; serving the worker opaque bytes",
            attachment.id,
            attachment.mime,
        )
    media_type = media.mime if media is not None else "application/octet-stream"
    extension = media.extension if media is not None else "bin"
    return FileResponse(
        path,
        media_type=media_type,
        headers={
            "Cache-Control": "no-store",
            "Content-Security-Policy": ATTACHMENT_CSP,
            "Content-Disposition": f'attachment; filename="{attachment.id}.{extension}"',
        },
    )


@router.post("/jobs/{attachment_id}/result", status_code=204, response_class=Response)
def post_job_result(attachment_id: str, payload: TranscriberResultIn, db: SessionDep) -> None:
    attachment = transcripts.complete(
        db,
        attachment_id,
        payload.lease_id,
        transcript=payload.transcript,
        duration_ms=payload.duration_ms,
    )
    # Id, sizes and the worker's engine label only — never the transcript. `%r` on the
    # worker-supplied label so a newline in it cannot forge a log line.
    logger.info(
        "Worker result for attachment %s: %d chars, duration %s ms, engine %r",
        attachment.id,
        len(attachment.transcript or ""),
        payload.duration_ms,
        payload.engine,
    )


@router.post("/jobs/{attachment_id}/fail", status_code=204, response_class=Response)
def post_job_fail(attachment_id: str, payload: TranscriberFailIn, db: SessionDep) -> None:
    # `transcripts.fail` logs the attempt count and the worker's reason itself.
    transcripts.fail(db, attachment_id, payload.lease_id, reason=payload.reason)
