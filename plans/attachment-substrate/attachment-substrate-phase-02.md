## Notes for future plans (from Phase 1)

- Current alembic head after phase 1 is `f00f825dde4d` (`add_attachment`), not
  `9c1e5b7a3d20` — any new migration's `down_revision` must point at `f00f825dde4d`.
- The `attachment.sha256` CHECK constraint (`attachment_sha256_len`) only enforces
  `length(sha256) = 64`, not hex-ness — `blobs.is_valid_digest` is stricter (lowercase hex
  only). The service-layer write path must call `is_valid_digest` (or rely on
  `blobs.put_stream`/`put_bytes`, which always return a valid digest) before ever trusting a
  `sha256` value that didn't come from hashing the bytes itself.
- `blobs.BlobRef.created` is best-effort under concurrent identical-content writers — two
  callers racing to store the same never-before-seen bytes can both see `created=True`
  (`Path.replace` doesn't raise on that race; only a Windows open-handle conflict does). Fine
  for logging a dedupe, but don't gate a once-only side effect on it.

# Plan: Attachment substrate — Phase 2: Domain service + trash semantics

## Phase Context

Phase 2 of 6. Phase 1 built the content-addressed blob store (`attachments/blobs.py`), the
`Attachment` model with its migration, and the `Entry.attachments` relationship that filters
tombstones.

This phase adds the domain layer that owns every attachment write: a mime allowlist and
magic-byte sniffer, the service functions (`add`, `list`, `trash`, `restore`, `set_caption`)
with the readable/writable guards composed from the existing visibility predicate, and the
`jobs/purge.py` change that keeps the one hard-delete path in the codebase honest about files.
Still no HTTP surface — that is phase 3.

Run this after `attachment-substrate-phase-01.md` is complete and all its tests pass.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

## Context

Every other write in this backend goes through a domain service, never the ORM directly, so the
sync push path and the HTTP path inherit the same guards rather than restating them
(`sync/service.py`'s module docstring is explicit about this). Attachments must join that
pattern before any route exists, or the route will become the place the rules live.

The interesting decisions here are about trash. Under "memories are sacred", an attachment's
row is soft-deleted and its **file is never touched**; trashing the parent entry does *not*
tombstone its attachments (restoring the entry must bring the photos back); and the purge job
— the codebase's only hard delete, off by default — must delete attachment rows so an expired
entry can go, while deliberately orphaning their blobs on disk.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Write guard: visible → journaler-owned → not trashed | `backend/src/evertold/journals/service.py::_require_writable_entry` |
| Read guard | `backend/src/evertold/journals/service.py::_get_visible_entry` |
| Error types shown to a person | `from evertold.journals.service import NotFoundError, ForbiddenError, ConflictStateError` |
| Rev bump when an entry's *audience or shape* changed off-row | `from evertold.sync.revision import touch, soft_delete, restore` |
| Small-service shape with its own error types and a per-entry cap | `backend/src/evertold/reactions/service.py` (`TooManyReactionsError`, `_reachable_entry`) |
| Blob store | `from evertold.attachments import blobs` (phase 1) |
| The only hard-delete path | `backend/src/evertold/jobs/purge.py::purge_expired_trash`, `::_detach_references` |
| Settings | `from evertold.config import get_settings` → `attachment_root`, `max_attachment_bytes` |

## Approach

`attachments/mime.py` is a leaf module: a frozen allowlist mapping sniffed magic bytes to
`(mime, AttachmentKind)`, plus `sniff(head: bytes, declared: str | None)`. The declared
content-type is used only as a tiebreaker where the magic bytes are ambiguous (ISO-BMFF
`ftyp` boxes cover both HEIC photos and M4A audio); what gets stored is always what was
sniffed. Anything unrecognised is refused — an allowlist, never a blocklist.

`attachments/service.py` mirrors `reactions/service.py`: module-level error classes, a private
guard that composes the journals service's existing ones, and public functions that take a
`Session` and a `person_id`. Every mutation ends with `touch(entry)` so the entry's `rev`
moves and phase 4's nested sync payload reaches clients with no new machinery.

The purge change is small but is the phase's one genuinely dangerous edit, so it gets its own
step and its own escalation.

## Implementation Steps

**Model profile:** 2 opus · 3 sonnet · 1 haiku — assumes `/implement-plan` runs on Sonnet;
`opus` steps escalate to a subagent.

### Step 1 — The mime allowlist and sniffer
**Model:** sonnet — a self-contained leaf module, fully specified.

Create `backend/src/evertold/attachments/mime.py`:

```python
"""What kinds of file this instance will accept, decided by looking at the bytes.

An allowlist, never a blocklist, and the *sniffed* type wins over the declared one. A browser
sends whatever `Content-Type` it likes on a multipart part; storing that string and later
echoing it back as a response header is how a text/html payload gets served from your own
origin. So the first bytes of the file decide, the declared value is consulted only where the
container format is genuinely ambiguous, and an unrecognised file is refused.

No SVG, deliberately: it is a document format that executes script, and nothing about
"attach a photo of your wedding" needs it.
"""

from dataclasses import dataclass

from evertold.models import AttachmentKind

MAX_SNIFF_BYTES = 32


class UnsupportedMediaError(Exception):
    """The file is not a kind this instance stores. The message is shown to the person."""


@dataclass(frozen=True)
class MediaType:
    mime: str
    kind: AttachmentKind
    #: Extension used when naming a downloaded copy. Never used to build a stored path —
    #: blobs are named by their hash and carry no extension at all.
    extension: str


#: (offset, magic) -> MediaType, checked in order. Kept as a tuple of tuples rather than a
#: dict so the ordering is explicit: the ISO-BMFF entries below overlap and the first match
#: must be the more specific one.
_SIGNATURES: tuple[tuple[int, bytes, MediaType], ...] = (
    (0, b"\xff\xd8\xff", MediaType("image/jpeg", AttachmentKind.photo, "jpg")),
    (0, b"\x89PNG\r\n\x1a\n", MediaType("image/png", AttachmentKind.photo, "png")),
    (0, b"GIF87a", MediaType("image/gif", AttachmentKind.photo, "gif")),
    (0, b"GIF89a", MediaType("image/gif", AttachmentKind.photo, "gif")),
    (0, b"OggS", MediaType("audio/ogg", AttachmentKind.audio, "ogg")),
    (0, b"ID3", MediaType("audio/mpeg", AttachmentKind.audio, "mp3")),
    (0, b"\xff\xfb", MediaType("audio/mpeg", AttachmentKind.audio, "mp3")),
    (0, b"\xff\xf3", MediaType("audio/mpeg", AttachmentKind.audio, "mp3")),
    (0, b"\x1a\x45\xdf\xa3", MediaType("audio/webm", AttachmentKind.audio, "webm")),
)

#: `ftyp` brands at offset 4, for the two ISO-BMFF families a phone actually produces.
_FTYP_BRANDS: tuple[tuple[bytes, MediaType], ...] = (
    (b"heic", MediaType("image/heic", AttachmentKind.photo, "heic")),
    (b"heix", MediaType("image/heic", AttachmentKind.photo, "heic")),
    (b"heif", MediaType("image/heif", AttachmentKind.photo, "heif")),
    (b"mif1", MediaType("image/heif", AttachmentKind.photo, "heif")),
    (b"M4A ", MediaType("audio/mp4", AttachmentKind.audio, "m4a")),
    (b"mp42", MediaType("audio/mp4", AttachmentKind.audio, "m4a")),
    (b"isom", MediaType("audio/mp4", AttachmentKind.audio, "m4a")),
)

#: RIFF containers: the form type at offset 8 is what distinguishes them.
_RIFF_FORMS: tuple[tuple[bytes, MediaType], ...] = (
    (b"WEBP", MediaType("image/webp", AttachmentKind.photo, "webp")),
    (b"WAVE", MediaType("audio/wav", AttachmentKind.audio, "wav")),
)

#: Every type this instance can store, for the error message and for the export format doc.
SUPPORTED: tuple[MediaType, ...] = tuple(
    {
        media.mime: media
        for _, _, media in _SIGNATURES
    }.values()
) + tuple({media.mime: media for _, media in _FTYP_BRANDS}.values()) + tuple(
    {media.mime: media for _, media in _RIFF_FORMS}.values()
)


def sniff(head: bytes) -> MediaType:
    """The media type of a file from its first bytes, or `UnsupportedMediaError`.

    `head` must be at least `MAX_SNIFF_BYTES` long unless the whole file is shorter.
    """
    for offset, magic, media in _SIGNATURES:
        if head[offset : offset + len(magic)] == magic:
            return media

    if head[4:8] == b"ftyp":
        brand = head[8:12]
        for candidate, media in _FTYP_BRANDS:
            if brand == candidate:
                return media

    if head[0:4] == b"RIFF":
        form = head[8:12]
        for candidate, media in _RIFF_FORMS:
            if form == candidate:
                return media

    raise UnsupportedMediaError(
        "We can take photos and voice recordings, but not that kind of file."
    )


def media_for_mime(mime: str) -> MediaType | None:
    """The `MediaType` for a stored mime string. Used by the importer, which has a record
    rather than bytes, and by the download-filename builder."""
    for media in SUPPORTED:
        if media.mime == mime:
            return media
    return None
```

Then edit `backend/src/evertold/attachments/__init__.py` to re-export the public surface:
`blobs`, `mime`, and (after step 2) the service functions and error types, matching how other
domain packages expose themselves.

### Step 2 — The attachment service
**Model:** opus — the read guard composes `visible_entry_filter` through the journals service and decides who may reach a trashed attachment; a mistake here is a silent visibility leak, which is the codebase's designated escalation trigger.

Create `backend/src/evertold/attachments/service.py`. It is the only module allowed to write
`Attachment` rows. Full specification:

Imports:
```python
import logging
from collections.abc import Iterable
from pathlib import Path

import sqlalchemy as sa
from sqlalchemy.orm import Session

from evertold.attachments import blobs
from evertold.attachments.mime import MediaType, UnsupportedMediaError, sniff
from evertold.config import get_settings
from evertold.journals.service import (
    ConflictStateError,
    NotFoundError,
    _get_visible_entry,
    _require_writable_entry,
)
from evertold.models import Attachment, Entry
from evertold.sync.revision import restore as restore_row
from evertold.sync.revision import soft_delete, touch
```

If importing the two underscore-prefixed guards from `journals/service.py` reads badly to the
implementer, promote them to public names (`get_visible_entry`, `require_writable_entry`) in
that module and update its existing call sites — a rename, not a behaviour change. Do **not**
reimplement either guard here.

Module docstring — say this, in the codebase's voice:

> Attachment writes, and the one place they are allowed to happen. Composes the journals
> service's existing guards rather than restating them, exactly as `sync/service.py` does, so
> an attachment inherits the journaler-only rule, the trash guard and the visibility predicate
> for free. **Nothing here ever deletes a blob.** Trashing an attachment tombstones its row
> and leaves the file untouched, because a family that un-trashes a photo six months later
> must get the photo back, not a broken image.

Constants and errors:

```python
logger = logging.getLogger(__name__)

#: Per-entry ceiling. A memory with more than this many files is a mistake or an import loop,
#: not a story. Bounded for the same reason `reactions/service.py` bounds reactions per entry:
#: a runaway client must not be able to make one entry's payload unbounded.
MAX_ATTACHMENTS_PER_ENTRY = 24


class TooManyAttachmentsError(Exception):
    """This entry already holds as many files as one memory may."""
```

Functions:

```python
def attachment_root() -> Path:
    """The blob store's root, created on first use."""
    root = get_settings().attachment_root
    root.mkdir(parents=True, exist_ok=True)
    return root


def readable_attachment(session: Session, person_id: str, attachment_id: str) -> Attachment:
    """An attachment this person may open, or `NotFoundError`.

    Two gates, and the second is the one that is easy to forget. First the *entry* must be
    readable, which is delegated to `journals/service.py::_get_visible_entry` and therefore to
    `visible_entry_filter` — so the whole grant/audience/share/trash story is inherited rather
    than restated, and a revoked Viewer stops being able to fetch bytes the moment their grant
    goes.

    Second, a **tombstoned attachment is the Journaler's alone**. `visible_entry_filter`
    already keeps a Viewer out of a trashed *entry*, but an attachment removed from a live
    entry is a different case its predicate knows nothing about: the entry stays perfectly
    visible, and without this clause the photo the elder just took down would still be one
    GET away for everybody it had been shared with. The Journaler keeps reaching it, which is
    what makes an undo meaningful.

    Never 403: a file you may not open is indistinguishable from one that does not exist,
    matching every other read path in this codebase.
    """
    attachment = session.get(Attachment, attachment_id)
    if attachment is None:
        raise NotFoundError("We couldn't find that file.")
    entry = _get_visible_entry(session, person_id, attachment.entry_id)
    if attachment.deleted_at is not None and not _is_journaler(session, person_id, entry):
        raise NotFoundError("We couldn't find that file.")
    return attachment
```

`_is_journaler(session, person_id, entry) -> bool` is a small private helper:
`session.get(Journal, entry.journal_id)` and compare `journaler_person_id`; import `Journal`
from `evertold.models`.

```python
def list_for_entry(
    session: Session, person_id: str, entry_id: str, *, include_trashed: bool = False
) -> list[Attachment]:
    """Live attachments on an entry this person may read, ordered as `Entry.attachments` is.

    `include_trashed` is honoured only for the Journaler; for anybody else it is ignored
    rather than refused, so a caller cannot use it as an oracle.
    """
```

Implementation: `_get_visible_entry` first, then a `select(Attachment)` filtered by
`entry_id`, `deleted_at.is_(None)` unless (`include_trashed` and journaler), ordered by
`Attachment.position, Attachment.created_at`.

```python
def add_attachment(
    session: Session,
    person_id: str,
    entry_id: str,
    chunks: Iterable[bytes],
    *,
    declared_filename: str | None = None,
    caption: str | None = None,
) -> Attachment:
    """Store a file against an entry and return its row.

    Order matters and is deliberate:

    1. `_require_writable_entry` — the caller must be the Journaler, and the entry must not be
       in the trash. Checked *before* a byte is written, so a stranger cannot use this endpoint
       to fill the NAS.
    2. The per-entry cap, counting live rows only.
    3. Sniff the first `MAX_SNIFF_BYTES` and refuse anything not on the allowlist. Done by
       peeking the head of the stream and re-prepending it, so an unsupported file is refused
       before the rest of it is ever read.
    4. `blobs.put_stream` under `max_attachment_bytes`.
    5. Insert the row, then `touch(entry)`.

    `touch(entry)` is what makes this reach clients. Attachments have no pull arm of their own
    (see `models/entry.py::Entry.attachments`), so the parent entry's `rev` moving is the
    entire sync mechanism — exactly as it is for a share-list change in
    `journals/service.py::set_visibility`. Forgetting it means the photo is on the server and
    on nobody's phone, with nothing failing.
    """
```

Implementation notes the escalated agent must honour:

- Peek the head with an explicit generator wrapper: pull chunks until at least
  `MAX_SNIFF_BYTES` bytes are buffered (or the stream ends), call `sniff(head)`, then feed
  `put_stream` a generator that yields the buffered head first and then the remaining chunks.
  Do not consume the whole stream to sniff it.
- On `UnsupportedMediaError` or `blobs.BlobTooLargeError`, let the exception propagate — phase
  3 maps them to 415 and 413. Do not swallow either into a generic error.
- `position` = `(max live position for the entry) + 1`, computed with a
  `sa.select(sa.func.max(Attachment.position))` scalar, `0` when there are none.
- `original_filename` is stored after being reduced to its basename with any directory
  component discarded (`Path(declared_filename).name`), and truncated to 255 characters. It is
  never used to build a path — say so in a comment.
- `mime` and `kind` come from the sniffed `MediaType`, never from anything the caller sent.
- Log at INFO: attachment id, entry id, kind, size, and whether the blob was newly created
  (`BlobRef.created`) so a dedupe is visible in the log.

```python
def set_caption(session: Session, person_id: str, attachment_id: str, caption: str | None) -> Attachment:
    """Edit the words about a file. Journaler-only; `touch(entry)` as every write does."""


def trash_attachment(session: Session, person_id: str, attachment_id: str) -> Attachment:
    """Take a file off an entry. The row is tombstoned; the FILE IS NOT TOUCHED.

    This is the 30-day-trash promise applied to attachments, and it is why nothing in this
    package ever unlinks a blob: an un-trash six months later must return the photograph, not
    a broken image. `jobs/purge.py` may eventually delete the row; the file still stays.
    """


def restore_attachment(session: Session, person_id: str, attachment_id: str) -> Attachment:
    """Put a trashed file back. Raises `NotFoundError` if its blob has gone missing from disk,
    with the plain-language message, rather than restoring a row that renders as a broken
    image — a missing blob means a database-only restore happened (docs/ops/BACKUPS.md)."""
```

Both `trash_attachment` and `restore_attachment` call `_require_writable_entry` on the parent
entry (so a trashed *entry*'s attachments cannot be reshuffled — `ConflictStateError`, "this
entry is in the trash, restore it first"), then `soft_delete` / `restore_row` on the
attachment, then `touch(entry)`.

### Step 3 — The purge job learns about attachments
**Model:** opus — `jobs/purge.py` is the codebase's only hard-delete path and carries the "memories are sacred" invariant in its docstring; an FK left unhandled here silently stops the job forever via its own `IntegrityError` skip branch.

Edit `backend/src/evertold/jobs/purge.py::_detach_references`.

`Attachment.entry_id` is a real `ForeignKey("entry.id")` with `PRAGMA foreign_keys=ON`
(`db.py`), so once an expired entry has attachments, `session.delete(entry)` raises
`IntegrityError`, gets caught by the existing per-entry `except IntegrityError` branch, and
that entry is skipped **forever** — silently, with only an ERROR log nobody reads. Add:

```python
    # Attachment rows die with the entry, exactly as shares do. Their BLOBS DO NOT: nothing
    # in this codebase ever unlinks a file from the content-addressed store, and this is the
    # one place that asymmetry is deliberate rather than incidental. Purge is already the
    # single irreversible act in the app and it is off by default; making it also delete
    # bytes off the disk — bytes another entry may legitimately share, since blobs are
    # content-addressed and refcount-free — is a second irreversible act nobody asked for.
    # The blobs those rows leave behind are reported by `attachments/integrity.py` and are
    # removed, if ever, by a deliberate ops action.
    orphaned = list(
        session.execute(
            sa.select(Attachment.sha256).where(Attachment.entry_id == entry_id)
        ).scalars()
    )
    session.execute(sa.delete(Attachment).where(Attachment.entry_id == entry_id))
    if orphaned:
        logger.warning(
            "Purging entry %s leaves %d attachment blob(s) with no row: %s. Files are kept "
            "on purpose; see attachments/integrity.py.",
            entry_id,
            len(orphaned),
            ", ".join(sorted(set(orphaned))),
        )
```

Add `Attachment` to the `from evertold.models import ...` line. Extend the
`purge_expired_trash` docstring's safety paragraph with one sentence: attachment rows go with
the entry, blobs never do.

### Step 4 — Package exports
**Model:** sonnet — small, but it is the import surface every later phase uses.

Finish `backend/src/evertold/attachments/__init__.py`: a module docstring naming the package's
job, and re-exports of `add_attachment`, `list_for_entry`, `readable_attachment`,
`restore_attachment`, `set_caption`, `trash_attachment`, `TooManyAttachmentsError`,
`UnsupportedMediaError`, `attachment_root`, plus the `blobs` module itself, with an explicit
`__all__`. Match the style of `backend/src/evertold/export/__init__.py`.

### Step 5 — Tests
**Model:** haiku — bodies transcribed from the Tests table; pytest and the existing fixtures are the verifier.

Create `backend/tests/test_attachment_mime.py` and `backend/tests/test_attachment_service.py`.
Reuse the existing `backend/tests/factories.py` helpers (`make_person`, `make_journal`,
`make_entry`, `make_audience`, `share_entry`) and phase 1's `make_attachment` and `blob_root`.

### Step 6 — Purge regression test
**Model:** sonnet — one focused test against the codebase's most dangerous function; worth its own step so it is not skipped under time pressure.

Add to `backend/tests/test_purge.py` (or create it if absent, matching the existing job tests'
shape): `test_purge_deletes_attachment_rows_and_keeps_blobs` — see the Tests table.

## Tests

| Test | Setup | Expected |
|---|---|---|
| `test_sniff_recognises_each_supported_type` | Parametrised over a JPEG, PNG, GIF, WebP (`RIFF….WEBP`), HEIC (`….ftypheic`), M4A (`….ftypM4A `), Ogg, WAV, WebM and MP3 header | Returns the expected `mime` and `kind` for each |
| `test_sniff_refuses_html_declared_as_jpeg` | `sniff(b"<!DOCTYPE html>...")` | Raises `UnsupportedMediaError` |
| `test_sniff_refuses_svg` | `sniff(b"<svg xmlns=...")` | Raises `UnsupportedMediaError` |
| `test_sniff_refuses_short_file` | `sniff(b"\xff")` | Raises `UnsupportedMediaError` |
| `test_add_attachment_stores_blob_and_row` | Journaler + published entry; a valid JPEG payload | Row has sniffed `mime="image/jpeg"`, `kind=photo`, correct `size_bytes` and `sha256`; the blob exists under `attachment_root` |
| `test_add_attachment_bumps_entry_rev` | Record `entry.rev`, add an attachment, flush | Entry's `rev` is strictly greater than before |
| `test_add_attachment_stores_sniffed_mime_not_declared` | Upload PNG bytes with `declared_filename="evil.html"` | Stored `mime == "image/png"`; `original_filename == "evil.html"` and is never used as a path |
| `test_add_attachment_strips_directory_from_filename` | `declared_filename="../../etc/passwd"` | `original_filename == "passwd"` |
| `test_add_attachment_refuses_over_ceiling` | Settings `max_attachment_bytes=1024`; a 2 KiB JPEG | Raises `blobs.BlobTooLargeError`; no row; `incoming/` empty |
| `test_add_attachment_refuses_unsupported_without_consuming_stream` | A generator yielding a text head then raising if pulled again | Raises `UnsupportedMediaError` (the generator's later chunks are never requested) |
| `test_add_attachment_refuses_non_journaler` | A Viewer with a grant on the journal | Raises `ForbiddenError` (or `NotFoundError` with no grant); no row, no blob |
| `test_add_attachment_refuses_trashed_entry` | Entry trashed first | Raises `ConflictStateError` |
| `test_add_attachment_enforces_per_entry_cap` | `MAX_ATTACHMENTS_PER_ENTRY` already present | Raises `TooManyAttachmentsError` |
| `test_add_attachment_positions_increment` | Add three attachments | `position` values are 0, 1, 2 |
| `test_add_attachment_dedupes_identical_bytes_across_entries` | Same JPEG on two entries | Two rows sharing one `sha256`; exactly one file in the store |
| `test_readable_attachment_allows_shared_viewer` | `custom` entry shared directly with a Viewer | Returns the attachment |
| `test_readable_attachment_refuses_viewer_without_grant` | Stranger person | Raises `NotFoundError` |
| `test_readable_attachment_refuses_viewer_after_grant_revoked` | Viewer with a grant, then the grant row deleted | Raises `NotFoundError` |
| `test_readable_attachment_hides_trashed_from_viewer_but_not_journaler` | Live standing entry, attachment trashed | Viewer: `NotFoundError`; Journaler: returns the row |
| `test_readable_attachment_refuses_viewer_on_trashed_entry` | Entry trashed, attachment live | Viewer: `NotFoundError`; Journaler: returns the row |
| `test_trash_attachment_keeps_the_file` | Trash an attachment | `attachment.deleted_at` set, entry `rev` bumped, `blobs.exists(root, sha)` is still `True`, and the attachment is absent from `entry.attachments` |
| `test_restore_attachment_returns_it` | Trash then restore | `deleted_at is None`; present in `entry.attachments` again |
| `test_restore_attachment_refuses_when_blob_is_missing` | Trash, delete the file from disk, restore | Raises `NotFoundError` with the plain-language message; row stays tombstoned |
| `test_trashing_entry_does_not_tombstone_its_attachments` | Trash the parent entry | Every `Attachment.deleted_at` is still `None`; restoring the entry brings them back |
| `test_purge_deletes_attachment_rows_and_keeps_blobs` | `purge_enabled=True`, entry trashed past the window, one attachment with a real blob | `purge_expired_trash` returns 1; entry and attachment rows gone; the blob file still exists; a WARNING naming the orphaned digest was logged |
| `test_purge_without_the_detach_would_have_been_skipped` | Same setup, assert the entry row is genuinely deleted (not skipped) | `session.get(Entry, id) is None` — this is the regression that proves the FK is handled |

## Verification

```powershell
cd backend; uv run pytest tests/test_attachment_mime.py tests/test_attachment_service.py tests/test_purge.py -x -q
cd backend; uv run pytest -n auto
cd backend; uv run ruff check src tests
```
