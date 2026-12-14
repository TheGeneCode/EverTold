"""Attachment writes, and the one place they are allowed to happen.

Composes the journals service's existing guards rather than restating them, exactly as
`sync/service.py` does, so an attachment inherits the journaler-only rule, the trash guard and
the visibility predicate for free. **Nothing here ever deletes a blob.** Trashing an attachment
tombstones its row and leaves the file untouched, because a family that un-trashes a photo six
months later must get the photo back, not a broken image.
"""

import logging
import uuid
from collections.abc import Iterable
from pathlib import Path

import sqlalchemy as sa
from sqlalchemy.orm import Session

from evertold.attachments import blobs

# Re-exported so the phase-3 router has one import site for everything it maps to a status
# code: `UnsupportedMediaError` -> 415, `ConflictStateError` -> 409. Neither is caught here —
# both propagate out of the functions below on purpose.
from evertold.attachments.mime import UnsupportedMediaError as UnsupportedMediaError
from evertold.attachments.mime import sniff_stream
from evertold.config import get_settings
from evertold.journals.service import ConflictStateError as ConflictStateError
from evertold.journals.service import (
    NotFoundError,
    _get_visible_entry,
    _require_writable_entry,
)
from evertold.models import Attachment, Entry, Journal, new_id
from evertold.models.attachment import AttachmentKind
from evertold.sync.revision import restore as restore_row
from evertold.sync.revision import soft_delete, touch

logger = logging.getLogger(__name__)

#: Per-entry ceiling. A memory with more than this many files is a mistake or an import loop,
#: not a story. Bounded for the same reason `reactions/service.py` bounds reactions per entry:
#: a runaway client must not be able to make one entry's payload unbounded.
MAX_ATTACHMENTS_PER_ENTRY = 24


#: A recording longer than six hours is a client bug, not a memory; the duration is dropped.
MAX_DURATION_MS = 6 * 3600 * 1000

# Longest image edge, in pixels, that is stored as display metadata. Far above anything this
# app's own client sends (photos/prepare.ts caps at 3200) so another client or an import is not
# refused. A value past it is dropped, not rejected: width/height only size a placeholder.
MAX_IMAGE_EDGE_PX = 20_000


class TooManyAttachmentsError(Exception):
    """This entry already holds as many files as one memory may."""


class InvalidAttachmentIdError(Exception):
    """The client-minted attachment id is not a canonical (lowercase, hyphenated) UUID."""


def is_canonical_uuid(value: str) -> bool:
    """True only for the lowercase, hyphenated 36-character spelling of a UUID.

    `uuid.UUID()` alone is not enough: it also parses `{...}`, `urn:uuid:...`, unhyphenated
    hex, uppercase, and strings with stray whitespace or CR/LF. Stored raw, a second spelling
    of a known id slips past the idempotency lookup (a duplicate row), and a CR/LF one breaks
    the `Content-Disposition` header on the transcriber's blob fetch. Round-tripping through
    `str(uuid.UUID(...))` admits exactly the form `new_id` and the client's `uuidv7` mint.

    >>> is_canonical_uuid("0190a6e4-0000-7000-8000-000000000000")
    True
    >>> is_canonical_uuid("0190A6E4-0000-7000-8000-000000000000")
    False
    """
    try:
        return str(uuid.UUID(value)) == value
    except ValueError:
        return False


def attachment_root() -> Path:
    """The blob store's root, created on first use."""
    root = get_settings().attachment_root
    root.mkdir(parents=True, exist_ok=True)
    return root


def _is_journaler(session: Session, person_id: str, entry: Entry) -> bool:
    """Whether this person writes the journal the entry belongs to.

    The Python-side twin of `visible_entry_filter`'s `is_journaler` branch, needed because the
    two questions this module asks about the trash — may this person see a tombstoned
    attachment, may they list one — are about the attachment rather than the entry, so the SQL
    predicate cannot answer them.
    """
    journal = session.get(Journal, entry.journal_id)
    return journal is not None and journal.journaler_person_id == person_id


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


def _writable_attachment(
    session: Session, person_id: str, attachment_id: str
) -> tuple[Attachment, Entry]:
    """The write guard for every mutation below: the row, and the entry it hangs off.

    The entry check is `_require_writable_entry`, so all three of its rules apply unchanged —
    visible, journaler-owned, not itself in the trash. A tombstoned *attachment* is still
    returned: `restore_attachment` could not exist otherwise, and its parent entry being
    writable is exactly the permission that matters.
    """
    attachment = session.get(Attachment, attachment_id)
    if attachment is None:
        raise NotFoundError("We couldn't find that file.")
    entry = _require_writable_entry(session, person_id, attachment.entry_id)
    return attachment, entry


def list_for_entry(
    session: Session, person_id: str, entry_id: str, *, include_trashed: bool = False
) -> list[Attachment]:
    """Live attachments on an entry this person may read, ordered as `Entry.attachments` is.

    `include_trashed` is honoured only for the Journaler; for anybody else it is ignored
    rather than refused, so a caller cannot use it as an oracle.
    """
    entry = _get_visible_entry(session, person_id, entry_id)
    show_trashed = include_trashed and _is_journaler(session, person_id, entry)

    statement = sa.select(Attachment).where(Attachment.entry_id == entry.id)
    if not show_trashed:
        statement = statement.where(Attachment.deleted_at.is_(None))
    # Same ordering as `models/entry.py::Entry.attachments`, so the list endpoint and the
    # entry's serialised array never disagree about which photo comes first.
    statement = statement.order_by(Attachment.position, Attachment.created_at)
    return list(session.execute(statement).scalars())


def _live_count(session: Session, entry_id: str) -> int:
    """How many live attachments this entry currently holds."""
    return session.execute(
        sa.select(sa.func.count(Attachment.id)).where(
            Attachment.entry_id == entry_id, Attachment.deleted_at.is_(None)
        )
    ).scalar_one()


def _next_position(session: Session, entry_id: str) -> int:
    """One past the highest live position on this entry, or 0 when it has none."""
    highest = session.execute(
        sa.select(sa.func.max(Attachment.position)).where(
            Attachment.entry_id == entry_id, Attachment.deleted_at.is_(None)
        )
    ).scalar_one()
    return 0 if highest is None else int(highest) + 1


def photo_dimensions(
    kind: AttachmentKind, width: int | None, height: int | None
) -> tuple[int | None, int | None]:
    """(width, height) to store, or (None, None).

    Only a photo has dimensions, and only as a pair: one side without the other cannot size
    anything. Each side must be 1..MAX_IMAGE_EDGE_PX. Client-declared and display-only.
    """
    if kind is not AttachmentKind.photo or width is None or height is None:
        return None, None
    if not (0 < width <= MAX_IMAGE_EDGE_PX and 0 < height <= MAX_IMAGE_EDGE_PX):
        return None, None
    return width, height


def add_attachment(
    session: Session,
    person_id: str,
    entry_id: str,
    chunks: Iterable[bytes],
    *,
    declared_filename: str | None = None,
    caption: str | None = None,
    attachment_id: str | None = None,
    duration_ms: int | None = None,
    width: int | None = None,
    height: int | None = None,
) -> Attachment:
    """Store a file against an entry and return its row.

    `width`/`height` come from the client, are kept for photos only (`photo_dimensions`), and an
    idempotent repeat (step 2) returns the existing row unchanged, dimensions included.

    Order matters and is deliberate:

    1. `_require_writable_entry` — the caller must be the Journaler, and the entry must not be
       in the trash. Checked *before* a byte is written, so a stranger cannot use this endpoint
       to fill the NAS.
    2. Idempotency: a client-minted `attachment_id` already stored on this entry returns that
       row without reading the stream; stored on another entry is a conflict. Before the cap so
       a retry of the 25th file is not refused as "too many".
    3. The per-entry cap, counting live rows only.
    4. Sniff the first `MAX_SNIFF_BYTES` and refuse anything not on the allowlist. Done by
       peeking the head of the stream and re-prepending it, so an unsupported file is refused
       before the rest of it is ever read.
    5. `blobs.put_stream` under `max_attachment_bytes`.
    6. Insert the row, then `touch(entry)`.

    `touch(entry)` is what makes this reach clients. Attachments have no pull arm of their own
    (see `models/entry.py::Entry.attachments`), so the parent entry's `rev` moving is the
    entire sync mechanism — exactly as it is for a share-list change in
    `journals/service.py::set_visibility`. Forgetting it means the photo is on the server and
    on nobody's phone, with nothing failing.
    """
    # Local import: `transcripts` imports this module (`_writable_attachment`), so a top-level
    # import here would be circular.
    from evertold.attachments import transcripts

    entry = _require_writable_entry(session, person_id, entry_id)

    if attachment_id is not None:
        if not is_canonical_uuid(attachment_id):
            raise InvalidAttachmentIdError("That recording id isn't valid.")
        existing = session.get(Attachment, attachment_id)
        if existing is not None:
            if existing.entry_id != entry.id:
                raise ConflictStateError("That recording belongs to another memory.")
            logger.info("duplicate upload of attachment %s on entry %s", attachment_id, entry.id)
            return existing

    if _live_count(session, entry.id) >= MAX_ATTACHMENTS_PER_ENTRY:
        raise TooManyAttachmentsError("That's as many files as one memory can hold.")

    # `UnsupportedMediaError` from here, and `blobs.BlobTooLargeError` from the write below,
    # both propagate untouched: phase 3 maps them to 415 and 413, and flattening either into a
    # generic error would cost the person the one sentence that says what to do differently.
    media, stream = sniff_stream(chunks)
    ref = blobs.put_stream(attachment_root(), stream, max_bytes=get_settings().max_attachment_bytes)

    # Reduced to a basename because it arrives from a client and a directory component in it
    # means somebody is probing. It is display metadata only — nothing in this codebase ever
    # builds a path from it; blobs are named by their own hash (`blobs.blob_path`).
    filename: str | None = None
    if declared_filename:
        filename = Path(declared_filename).name[:255] or None

    stored_width, stored_height = photo_dimensions(media.kind, width, height)
    attachment = Attachment(
        id=attachment_id or new_id(),
        entry_id=entry.id,
        # Both from the sniffed type, never from anything the caller declared.
        kind=media.kind,
        mime=media.mime,
        sha256=ref.sha256,
        size_bytes=ref.size_bytes,
        duration_ms=(
            duration_ms if duration_ms is not None and 0 < duration_ms <= MAX_DURATION_MS else None
        ),
        width=stored_width,
        height=stored_height,
        transcript_status=transcripts.initial_status(session, media.kind),
        original_filename=filename,
        caption=caption,
        position=_next_position(session, entry.id),
    )
    session.add(attachment)
    touch(entry)
    session.commit()
    logger.info(
        "Attached %s to entry %s (kind=%s, %d bytes, blob %s)",
        attachment.id,
        entry.id,
        media.kind,
        ref.size_bytes,
        "stored" if ref.created else "deduped",
    )
    return attachment


def set_caption(
    session: Session, person_id: str, attachment_id: str, caption: str | None
) -> Attachment:
    """Edit the words about a file. Journaler-only; `touch(entry)` as every write does."""
    attachment, entry = _writable_attachment(session, person_id, attachment_id)
    # Re-sending the caption a file already carries is not a change: burning a rev on it would
    # push a no-op to every client, the same reason `set_visibility` compares before touching.
    if attachment.caption != caption:
        attachment.caption = caption
        touch(entry)
        session.commit()
        logger.info("Captioned attachment %s on entry %s", attachment.id, entry.id)
    return attachment


def trash_attachment(session: Session, person_id: str, attachment_id: str) -> Attachment:
    """Take a file off an entry. The row is tombstoned; the FILE IS NOT TOUCHED.

    This is the 30-day-trash promise applied to attachments, and it is why nothing in this
    package ever unlinks a blob: an un-trash six months later must return the photograph, not
    a broken image. `jobs/purge.py` may eventually delete the row; the file still stays.
    """
    attachment, entry = _writable_attachment(session, person_id, attachment_id)
    if attachment.deleted_at is None:
        soft_delete(attachment)
        touch(entry)
        session.commit()
        logger.info("Trashed attachment %s on entry %s", attachment.id, entry.id)
    return attachment


def restore_attachment(session: Session, person_id: str, attachment_id: str) -> Attachment:
    """Put a trashed file back. Raises `NotFoundError` if its blob has gone missing from disk,
    with the plain-language message, rather than restoring a row that renders as a broken
    image — a missing blob means a database-only restore happened (docs/ops/BACKUPS.md)."""
    attachment, entry = _writable_attachment(session, person_id, attachment_id)
    if attachment.deleted_at is not None:
        if not blobs.exists(attachment_root(), attachment.sha256):
            logger.warning(
                "Refusing to restore attachment %s: blob %s is not in the store",
                attachment.id,
                attachment.sha256,
            )
            raise NotFoundError("We couldn't find the file for that attachment.")
        restore_row(attachment)
        touch(entry)
        session.commit()
        logger.info("Restored attachment %s on entry %s", attachment.id, entry.id)
    return attachment
