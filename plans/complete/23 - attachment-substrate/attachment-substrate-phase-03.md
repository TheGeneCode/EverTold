# Plan: Attachment substrate — Phase 3: HTTP surface

## Phase Context

Phase 3 of 6. Phase 1 built the blob store and the `attachment` table; phase 2 built
`attachments/service.py` (the only writer), the mime allowlist, and the purge-job change.

This phase puts them on the wire: a streaming multipart upload, an authenticated
Range-capable blob endpoint composed from the phase-2 read guard, trash/restore routes, the
body-limit ceiling for attachment uploads, and a rate-limit bucket. After this phase a photo
can be uploaded and fetched with `curl`; nothing about the offline mirror or export has
changed yet.

Run this after `attachment-substrate-phase-02.md` is complete and all its tests pass.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

## Context

The serve path is the security boundary of the whole substrate: it hands out raw bytes over a
URL that will end up in an `<img src>`. It must compose `visible_entry_filter` rather than
restate it, must never echo a client-declared content type, and must support `Range` or a
voice recording cannot be seeked. The upload path must bound the read itself — the middleware
ceiling is a backstop, not the limit.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Domain layer built in phase 2 | `from evertold.attachments import service as attachments_service` |
| Blob paths and errors | `from evertold.attachments import blobs` (`BlobMissingError`, `BlobTooLargeError`) |
| Media type helper for download names | `from evertold.attachments.mime import UnsupportedMediaError, media_for_mime` |
| Current person / steward dependency | `from evertold.auth.deps import CurrentPersonDep` |
| Rate-limit shape (bucket + `RateLimit` + 429 copy) | `backend/src/evertold/api/sync.py::_enforce_sync_rate_limit` |
| Streaming file response + background cleanup | `backend/src/evertold/api/export.py::_archive_response` |
| "Never `await file.read()` unbounded" | `backend/src/evertold/api/imports.py::_read_upload` |
| Two-ceiling body middleware | `backend/src/evertold/middleware/body_limit.py` |
| Domain-exception → status mapping | `backend/src/evertold/main.py::_ERROR_MAP` |
| Router registration | `backend/src/evertold/api/__init__.py` |
| Schemas package | `backend/src/evertold/api/schemas/__init__.py` and its sibling modules |

## Approach

Four routes in a new `api/attachments.py`, all thin: parse, call the service, serialize. The
blob route is the only one with real logic, and that logic is entirely about headers —
`FileResponse` (Starlette 1.3.1) already handles `Range`/206 and conditional requests, so the
route's job is to hand it the right path, the *stored* mime, a strong `ETag` (the sha256 is
one, for free), and a `Cache-Control` that is honest about both privacy and immutability.

The body-limit middleware currently branches on a path prefix. The attachment upload lives at
`/api/entries/{entry_id}/attachments`, which has a variable in the middle, so the prefix rule
cannot express it. Rather than distorting the route into `/api/uploads/...`, the middleware
gains a suffix rule beside the prefix rule, with the reasoning written down.

## Implementation Steps

**Model profile:** 1 opus · 4 sonnet · 1 haiku — assumes `/implement-plan` runs on Sonnet;
`opus` steps escalate to a subagent.

### Step 1 — Schemas
**Model:** sonnet — a small new schema module following `schemas/reactions.py` exactly.

Create `backend/src/evertold/api/schemas/attachments.py`:

```python
"""Schemas for attachments: what one looks like on the wire, and what may be edited."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from evertold.models import AttachmentKind


class AttachmentOut(BaseModel):
    """One file on an entry.

    Metadata only — the bytes are fetched separately from
    `GET /api/attachments/{id}/blob`, lazily, and are never precached into the offline
    mirror (docs/ARCHITECTURE.md §Attachments). `sha256` travels so a client can tell two
    attachments apart by content and so a future integrity check needs no extra call.

    Tombstoned attachments never appear here: `models/entry.py::Entry.attachments` filters
    them out, and their disappearance from the entry's array is what tells a mirror to drop
    them (see the strategy index).
    """

    model_config = ConfigDict(from_attributes=True)

    id: str
    entry_id: str
    kind: AttachmentKind
    mime: str
    sha256: str
    size_bytes: int
    original_filename: str | None
    caption: str | None
    position: int
    width: int | None
    height: int | None
    duration_ms: int | None
    created_at: datetime
    updated_at: datetime


class AttachmentCaptionIn(BaseModel):
    # Matches the column width. `None` clears the caption.
    caption: str | None = Field(default=None, max_length=2000)
```

Export `AttachmentOut` and `AttachmentCaptionIn` from
`backend/src/evertold/api/schemas/__init__.py`, in the file's existing alphabetical order and
`__all__`.

### Step 2 — Rate-limit setting
**Model:** sonnet — one field plus one `.env.example` line, mirroring `sync_attempts_per_minute`.

Edit `backend/src/evertold/config.py`, after `search_attempts_per_minute`:

```python
    # Uploading is the only route in the app that writes megabytes to disk, so this bucket is
    # a disk-fill guard rather than an abuse ceiling. Generous enough that scanning a shoebox
    # of photographs in one sitting never trips it; per device session, like sync, so a whole
    # household behind one NAT can never throttle itself.
    attachment_uploads_per_hour: int = Field(default=200, ge=1, le=10_000)
```

Add the matching commented entry to `.env.example` beside `EVERTOLD_MAX_UPLOAD_BYTES`, along
with `EVERTOLD_MAX_ATTACHMENT_BYTES=33554432` and its comment from phase 1 (comment on the
line **above** the key — this repo's `.env` files never carry inline comments).

### Step 3 — The upload and mutation routes
**Model:** sonnet — thin wiring over a service built in phase 2, with one specified streaming detail.

Create `backend/src/evertold/api/attachments.py` with a module docstring in the codebase's
voice, and:

```python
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
    caption: Annotated[str | None, Form()] = None,
) -> AttachmentOut:
    _enforce_upload_rate_limit(request, current)
    attachment = attachments_service.add_attachment(
        db,
        current.person.id,
        entry_id,
        _chunks(file),
        declared_filename=file.filename,
        caption=caption,
    )
    db.commit()
    logger.info(
        "Attachment %s (%s, %d bytes) added to entry %s",
        attachment.id,
        attachment.mime,
        attachment.size_bytes,
        entry_id,
    )
    return AttachmentOut.model_validate(attachment)
```

Match `api/entries.py`'s transaction posture for the `db.commit()` line — if the session
dependency already commits on exit there, drop it here rather than committing twice.

Then:

```python
@router.put("/attachments/{attachment_id}/caption")
def set_caption(...) -> AttachmentOut:

@router.post("/attachments/{attachment_id}/trash")
def trash_attachment(...) -> AttachmentOut:

@router.post("/attachments/{attachment_id}/restore")
def restore_attachment(...) -> AttachmentOut:
```

Each is three lines: call the service, `db.commit()` if the surrounding session dependency
does not (match what `api/entries.py` does — do not invent a different transaction posture),
`return AttachmentOut.model_validate(row)`.

### Step 4 — The blob serving route
**Model:** opus — this route composes `visible_entry_filter` (via the phase-2 guard) and hands out raw bytes under headers that decide whether a family's photograph can be cached by an intermediary or sniffed into an executable type. A mistake here fails silently and is the codebase's designated escalation trigger.

Add to `backend/src/evertold/api/attachments.py`:

```python
@router.get("/attachments/{attachment_id}/blob")
def get_attachment_blob(
    attachment_id: str, current: CurrentPersonDep, db: SessionDep
) -> FileResponse:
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
      so a repeat view is a 304 rather than a re-download over a family's DSL.
    * `Cache-Control: private, max-age=31536000, immutable`. `private` because these bytes are
      permission-gated and no shared cache may keep them; `immutable` is honest rather than
      optimistic, because the URL names a row whose `sha256` can never change — an edited
      photo is a new row with a new id.
    * `Content-Disposition: inline` with a filename built from the attachment id and the
      media type's extension, NEVER from `original_filename`. That column holds whatever a
      device called the file, quotes and newlines included, and it is not going into a
      response header.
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

    media = media_for_mime(attachment.mime)
    extension = media.extension if media is not None else "bin"
    return FileResponse(
        path,
        media_type=attachment.mime,
        headers={
            "ETag": f'"{attachment.sha256}"',
            "Cache-Control": "private, max-age=31536000, immutable",
            "Content-Disposition": f'inline; filename="{attachment.id}.{extension}"',
        },
    )
```

Two checks the escalated agent must make and record:

1. `middleware/security_headers.py` already sets `X-Content-Type-Options: nosniff` on every
   response (line 33). Confirm it applies to this route — it is registered app-wide — and do
   **not** add a duplicate header here. If it turns out to be scoped, add `nosniff` to this
   response and say why in a comment.
2. `FileResponse` sets `Content-Length` and `Last-Modified` itself. Do not set either; a
   hand-set `Content-Length` beside a 206 is a corrupt response.

### Step 5 — Wire the router, the body limit, and the error map
**Model:** sonnet — three small edits, each in a file with an obvious existing pattern.

**5a.** `backend/src/evertold/api/__init__.py`: import
`from evertold.api.attachments import router as attachments_router` (alphabetical, before
`auth_router`) and `api_router.include_router(attachments_router)` after `entries_router` —
the routes hang off entries and attachments both, so placing it there keeps the OpenAPI
grouping sensible.

**5b.** `backend/src/evertold/middleware/body_limit.py`: add beside `_UPLOAD_PREFIX`:

```python
#: Paths ending here get `max_attachment_bytes`. A suffix rather than a prefix because the
#: upload route is `/api/entries/{entry_id}/attachments` — the variable sits in the middle, so
#: there is no prefix that names it. Matching the suffix also matches the (bodyless) GET on
#: the same path, which costs nothing: a limit only ever applies to a body.
_ATTACHMENT_SUFFIX = "/attachments"
```

and in `_limit_for`, between the upload-prefix branch and the default:

```python
        if path.endswith(_ATTACHMENT_SUFFIX):
            return settings.max_attachment_bytes
```

Order matters: the import prefix is checked first so a future import route under
`/api/admin/import/attachments` could never be narrowed to the smaller ceiling. Add that
sentence as a comment.

**5c.** `backend/src/evertold/main.py`: add to `_ERROR_MAP`, keeping the file's grouping:

```python
    (UnsupportedMediaError, 415, "We can take photos and voice recordings, but not that."),
    (TooManyAttachmentsError, 409, "That's plenty of files for one memory."),
    (BlobTooLargeError, 413, "That file is too big for us to take."),
    (BlobError, 400, "We couldn't read that file."),
```

with the matching imports. `BlobError` must come **after** `BlobTooLargeError` in the list —
`BlobTooLargeError` subclasses it, and Starlette's handler lookup walks the MRO, so a base
class registered first would swallow the more specific 413. Add that as a comment; it is
exactly the kind of thing that fails silently.

### Step 6 — Tests
**Model:** haiku — API tests transcribed from the table, using the existing `steward_client` / TestClient fixtures in `backend/tests/factories.py`.

Create `backend/tests/test_api_attachments.py`.

## Tests

| Test | Setup | Expected |
|---|---|---|
| `test_upload_returns_201_and_metadata` | Journaler session, published entry, a real 1 KiB JPEG posted as multipart | 201; body has `kind == "photo"`, `mime == "image/jpeg"`, correct `sha256` and `size_bytes`; the blob is on disk |
| `test_upload_stores_sniffed_type_not_declared` | Post PNG bytes with `content-type: image/jpeg` on the part | Stored and returned `mime == "image/png"` |
| `test_upload_rejects_unsupported_type` | Post `b"<html>"` | 415 with the plain-language detail |
| `test_upload_rejects_oversize_via_middleware` | Settings `max_attachment_bytes=2048`; post 4 KiB with a `Content-Length` | 413, and the route never runs (no row, no blob, `incoming/` empty) |
| `test_upload_rejects_oversize_when_streamed` | Same ceiling, chunked request with no `Content-Length` | 413 — the streaming guard, not the declared-length one |
| `test_upload_requires_journaler` | Viewer session with a grant | 403; no row |
| `test_upload_rate_limited` | `attachment_uploads_per_hour=1`; two uploads | Second is 429 |
| `test_blob_served_to_journaler` | Upload then GET the blob | 200; body equals the uploaded bytes; `Content-Type` is the stored mime; `ETag` is `"<sha256>"`; `Cache-Control` contains `private` and `immutable` |
| `test_blob_supports_range` | GET with `Range: bytes=0-9` | 206; `Content-Range` present; body is the first 10 bytes |
| `test_blob_returns_304_for_matching_etag` | GET with `If-None-Match: "<sha256>"` | 304 with an empty body |
| `test_blob_content_disposition_ignores_original_filename` | Upload with `filename='ev"il\n.jpg'` | `Content-Disposition` contains `<attachment_id>.jpg` and no quote or newline from the original |
| `test_blob_refused_to_stranger` | Person with no grant | 404 (not 403 — no existence oracle) |
| `test_blob_refused_after_grant_revoked` | Viewer fetches once (200), grant deleted, fetches again | 404 |
| `test_blob_refused_on_private_entry_to_viewer` | `private` entry with an attachment | Viewer 404; Journaler 200 |
| `test_blob_of_trashed_attachment_journaler_only` | Trash the attachment | Journaler 200; shared Viewer 404 |
| `test_blob_404_when_file_missing` | Delete the file from the store, keep the row | 404 with the plain-language detail, and an ERROR log naming the sha256 |
| `test_blob_rejects_anonymous` | No session cookie | 401/403 per `CurrentPersonDep`'s existing behaviour for other routes |
| `test_trash_and_restore_round_trip` | POST trash then restore | Both 200; after trash the entry's `GET /api/entries/{id}` no longer lists it; after restore it does |
| `test_caption_edit` | PUT a caption, then clear it with `null` | 200 both times; `caption` reflects each |
| `test_entry_body_limit_unchanged` | POST a 2 MiB JSON body to `/api/entries/{id}` | Still 413 under `max_request_bytes` — the suffix rule did not widen anything else |

## Verification

```powershell
cd backend; uv run pytest tests/test_api_attachments.py -x -q
cd backend; uv run pytest -n auto
cd backend; uv run ruff check src tests
```

Manual smoke test against `just dev-api` with a dev session cookie:

```powershell
curl.exe -b "evertold_session=dev-steward-token" -F "file=@some.jpg" http://localhost:8000/api/entries/<entry_id>/attachments
curl.exe -b "evertold_session=dev-steward-token" -D - -o out.jpg http://localhost:8000/api/attachments/<id>/blob
curl.exe -b "evertold_session=dev-steward-token" -H "Range: bytes=0-9" -D - -o NUL http://localhost:8000/api/attachments/<id>/blob
```

The second must show `ETag`, `Cache-Control: private, max-age=31536000, immutable` and
`X-Content-Type-Options: nosniff`; the third must return `206 Partial Content`.
