"""Attachment service: writes and visibility."""

import hashlib
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from factories import (
    make_attachment,
    make_entry,
    make_grant,
    make_journal,
    make_person,
    share_entry,
)
from sqlalchemy.orm import Session

from evertold.attachments import blobs
from evertold.attachments.mime import UnsupportedMediaError
from evertold.attachments.service import (
    MAX_ATTACHMENTS_PER_ENTRY,
    InvalidAttachmentIdError,
    TooManyAttachmentsError,
    add_attachment,
    is_canonical_uuid,
    list_for_entry,
    photo_dimensions,
    readable_attachment,
    restore_attachment,
    set_caption,
    trash_attachment,
)
from evertold.config import get_settings
from evertold.journals.service import (
    ConflictStateError,
    ForbiddenError,
    NotFoundError,
)
from evertold.journals.service import (
    trash_entry as trash_entry_service,
)
from evertold.models import Attachment, Entry, EntryStatus, GrantRole, Journal, Visibility
from evertold.models.attachment import AttachmentKind


@pytest.mark.parametrize(
    ("kind", "width", "height", "expected"),
    [
        (AttachmentKind.photo, 800, 600, (800, 600)),
        (AttachmentKind.photo, None, 600, (None, None)),
        (AttachmentKind.photo, 800, None, (None, None)),
        (AttachmentKind.photo, 0, 600, (None, None)),
        (AttachmentKind.photo, 20_000, 1, (20_000, 1)),
        (AttachmentKind.photo, 20_001, 1, (None, None)),
        (AttachmentKind.audio, 800, 600, (None, None)),
    ],
)
def test_photo_dimensions_cells(
    kind: AttachmentKind,
    width: int | None,
    height: int | None,
    expected: tuple[int | None, int | None],
) -> None:
    assert photo_dimensions(kind, width, height) == expected


def test_add_attachment_stores_photo_dimensions(db_session: Session) -> None:
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, status=EntryStatus.published)
    jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 28

    attachment = add_attachment(db_session, journaler.id, entry.id, [jpeg], width=3200, height=2400)

    assert (attachment.width, attachment.height) == (3200, 2400)


def test_add_attachment_repeat_keeps_original_dimensions(db_session: Session) -> None:
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, status=EntryStatus.published)
    jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 28
    attachment_id = str(uuid.uuid4())

    first = add_attachment(
        db_session, journaler.id, entry.id, [jpeg], attachment_id=attachment_id, width=10, height=10
    )
    second = add_attachment(
        db_session, journaler.id, entry.id, [jpeg], attachment_id=attachment_id, width=99, height=99
    )

    assert second.id == first.id
    assert (second.width, second.height) == (10, 10)


def test_add_attachment_stores_blob_and_row(db_session: Session, blob_root: Path) -> None:
    """Adding an attachment stores the blob and creates a row."""
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, status=EntryStatus.published)

    jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 28
    attachment = add_attachment(db_session, journaler.id, entry.id, [jpeg])

    assert attachment.mime == "image/jpeg"
    assert attachment.kind.value == "photo"
    assert attachment.size_bytes == 32
    assert blobs.exists(blob_root, attachment.sha256)
    assert attachment.position == 0


def test_add_attachment_bumps_entry_rev(db_session: Session) -> None:
    """Entry rev increases after adding an attachment."""
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, status=EntryStatus.published)
    rev_before = entry.rev

    jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 28
    add_attachment(db_session, journaler.id, entry.id, [jpeg])

    db_session.refresh(entry)
    assert entry.rev > rev_before


def test_add_attachment_stores_sniffed_mime_not_declared(
    db_session: Session, blob_root: Path
) -> None:
    """Attachment stores sniffed mime, not the declared filename's type."""
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, status=EntryStatus.published)

    png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 24
    attachment = add_attachment(
        db_session, journaler.id, entry.id, [png], declared_filename="evil.html"
    )

    assert attachment.mime == "image/png"
    assert attachment.original_filename == "evil.html"


def test_add_attachment_strips_directory_from_filename(db_session: Session) -> None:
    """Path components in declared filename are stripped."""
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, status=EntryStatus.published)

    jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 28
    attachment = add_attachment(
        db_session, journaler.id, entry.id, [jpeg], declared_filename="../../etc/passwd"
    )

    assert attachment.original_filename == "passwd"


def test_add_attachment_refuses_over_ceiling(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A file exceeding max_attachment_bytes is refused."""
    monkeypatch.setenv("EVERTOLD_MAX_ATTACHMENT_BYTES", "1024")
    get_settings.cache_clear()
    try:
        journaler = make_person(db_session)
        journal = make_journal(db_session, journaler)
        entry = make_entry(db_session, journal, status=EntryStatus.published)

        jpeg_header = b"\xff\xd8\xff\xe0" + b"\x00" * 28
        large_payload = jpeg_header + b"X" * 2048

        with pytest.raises(blobs.BlobTooLargeError):
            add_attachment(db_session, journaler.id, entry.id, [large_payload])

        # No row should be created
        assert len(list_for_entry(db_session, journaler.id, entry.id)) == 0
    finally:
        get_settings.cache_clear()


def test_add_attachment_refuses_unsupported_without_consuming_stream(
    db_session: Session,
) -> None:
    """An unsupported file is rejected before the stream is fully consumed."""
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, status=EntryStatus.published)

    def chunked() -> object:
        """A generator that raises if pulled past the first chunk."""
        yield b"<!DOCTYPE html>" + b"\x00" * 17
        raise RuntimeError("Should not reach here")

    with pytest.raises(UnsupportedMediaError):
        add_attachment(db_session, journaler.id, entry.id, chunked())


def test_add_attachment_refuses_non_journaler(db_session: Session) -> None:
    """A non-journaler cannot add attachments."""
    journaler = make_person(db_session)
    viewer = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(
        db_session, journal, status=EntryStatus.published, visibility=Visibility.custom
    )
    make_grant(db_session, journal, viewer, role=GrantRole.viewer)
    share_entry(db_session, entry, person=viewer)

    jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 28

    with pytest.raises(ForbiddenError):
        add_attachment(db_session, viewer.id, entry.id, [jpeg])


def test_add_attachment_refuses_trashed_entry(db_session: Session) -> None:
    """Cannot add attachment to a trashed entry."""
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, status=EntryStatus.published)
    trash_entry_service(db_session, journaler.id, entry.id)

    jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 28

    with pytest.raises(ConflictStateError):
        add_attachment(db_session, journaler.id, entry.id, [jpeg])


def test_add_attachment_enforces_per_entry_cap(db_session: Session) -> None:
    """Cannot add more than MAX_ATTACHMENTS_PER_ENTRY to one entry."""
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, status=EntryStatus.published)

    jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 28

    # Fill to the cap
    for _ in range(MAX_ATTACHMENTS_PER_ENTRY):
        add_attachment(db_session, journaler.id, entry.id, [jpeg])

    # Next one should fail
    with pytest.raises(TooManyAttachmentsError):
        add_attachment(db_session, journaler.id, entry.id, [jpeg])


def test_add_attachment_positions_increment(db_session: Session) -> None:
    """Successive attachments get positions 0, 1, 2, etc."""
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, status=EntryStatus.published)

    jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 28

    a1 = add_attachment(db_session, journaler.id, entry.id, [jpeg])
    a2 = add_attachment(db_session, journaler.id, entry.id, [jpeg])
    a3 = add_attachment(db_session, journaler.id, entry.id, [jpeg])

    assert a1.position == 0
    assert a2.position == 1
    assert a3.position == 2


def test_add_attachment_dedupes_identical_bytes_across_entries(
    db_session: Session, blob_root: Path
) -> None:
    """Same bytes on two entries share one blob and one sha256."""
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry1 = make_entry(db_session, journal, status=EntryStatus.published)
    entry2 = make_entry(db_session, journal, status=EntryStatus.published)

    jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 28

    a1 = add_attachment(db_session, journaler.id, entry1.id, [jpeg])
    a2 = add_attachment(db_session, journaler.id, entry2.id, [jpeg])

    assert a1.sha256 == a2.sha256
    # Walk the blob store to count files
    file_count = sum(1 for _ in blobs.iter_digests(blob_root))
    assert file_count == 1


def test_readable_attachment_allows_shared_viewer(db_session: Session) -> None:
    """A viewer with share access can read an attachment."""
    journaler = make_person(db_session)
    viewer = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(
        db_session, journal, status=EntryStatus.published, visibility=Visibility.custom
    )
    make_grant(db_session, journal, viewer, role=GrantRole.viewer)
    share_entry(db_session, entry, person=viewer)

    attachment = make_attachment(db_session, entry)
    db_session.commit()

    result = readable_attachment(db_session, viewer.id, attachment.id)
    assert result.id == attachment.id


def test_readable_attachment_refuses_viewer_without_grant(db_session: Session) -> None:
    """A stranger cannot read an attachment."""
    journaler = make_person(db_session)
    stranger = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, status=EntryStatus.published)

    attachment = make_attachment(db_session, entry)
    db_session.commit()

    with pytest.raises(NotFoundError):
        readable_attachment(db_session, stranger.id, attachment.id)


def test_readable_attachment_refuses_viewer_after_grant_revoked(db_session: Session) -> None:
    """A viewer cannot read after their grant is deleted."""
    journaler = make_person(db_session)
    viewer = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, status=EntryStatus.published)
    grant = make_grant(db_session, journal, viewer, role=GrantRole.viewer)

    attachment = make_attachment(db_session, entry)
    db_session.commit()

    # Revoke the grant
    db_session.delete(grant)
    db_session.commit()

    with pytest.raises(NotFoundError):
        readable_attachment(db_session, viewer.id, attachment.id)


def test_readable_attachment_hides_trashed_from_viewer_but_not_journaler(
    db_session: Session,
) -> None:
    """Viewer cannot read a trashed attachment, but journaler can."""
    journaler = make_person(db_session)
    viewer = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, status=EntryStatus.published)
    make_grant(db_session, journal, viewer, role=GrantRole.viewer)
    share_entry(db_session, entry, person=viewer)

    attachment = make_attachment(db_session, entry)
    db_session.commit()

    # Trash the attachment
    trash_attachment(db_session, journaler.id, attachment.id)

    # Viewer sees NotFoundError
    with pytest.raises(NotFoundError):
        readable_attachment(db_session, viewer.id, attachment.id)

    # Journaler can still see it
    result = readable_attachment(db_session, journaler.id, attachment.id)
    assert result.id == attachment.id


def test_readable_attachment_refuses_viewer_on_trashed_entry(db_session: Session) -> None:
    """Viewer cannot read any attachment from a trashed entry."""
    journaler = make_person(db_session)
    viewer = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, status=EntryStatus.published)
    make_grant(db_session, journal, viewer, role=GrantRole.viewer)
    share_entry(db_session, entry, person=viewer)

    attachment = make_attachment(db_session, entry)
    db_session.commit()

    # Trash the entry
    trash_entry_service(db_session, journaler.id, entry.id)

    # Viewer sees NotFoundError
    with pytest.raises(NotFoundError):
        readable_attachment(db_session, viewer.id, attachment.id)

    # Journaler can still see it
    result = readable_attachment(db_session, journaler.id, attachment.id)
    assert result.id == attachment.id


def test_trash_attachment_keeps_the_file(db_session: Session, blob_root: Path) -> None:
    """Trashing an attachment tombstones the row and keeps the file."""
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, status=EntryStatus.published)

    jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 28
    attachment = add_attachment(db_session, journaler.id, entry.id, [jpeg])
    sha256 = attachment.sha256
    rev_before = entry.rev
    entry_id = entry.id

    trash_attachment(db_session, journaler.id, attachment.id)

    # Reload to check state
    db_session.expire_all()
    attachment = db_session.get(Attachment, attachment.id)
    entry = db_session.get(Entry, entry_id)

    assert attachment.deleted_at is not None
    # Entry rev bumped
    assert entry.rev > rev_before
    # File still exists
    assert blobs.exists(blob_root, sha256)
    # Not in entry.attachments
    db_session.refresh(entry)
    assert attachment.id not in [a.id for a in entry.attachments]


def test_restore_attachment_returns_it(db_session: Session) -> None:
    """Restoring a trashed attachment brings it back."""
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, status=EntryStatus.published)

    jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 28
    attachment = add_attachment(db_session, journaler.id, entry.id, [jpeg])
    trash_attachment(db_session, journaler.id, attachment.id)

    restored = restore_attachment(db_session, journaler.id, attachment.id)

    assert restored.deleted_at is None
    # Should be in entry.attachments again
    db_session.refresh(entry)
    assert restored.id in [a.id for a in entry.attachments]


def test_restore_attachment_refuses_when_blob_is_missing(
    db_session: Session, blob_root: Path
) -> None:
    """Restore fails if the blob is missing from disk."""
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, status=EntryStatus.published)

    jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 28
    attachment = add_attachment(db_session, journaler.id, entry.id, [jpeg])
    sha256 = attachment.sha256
    trash_attachment(db_session, journaler.id, attachment.id)

    # Delete the blob file from disk
    blob_path = blobs.blob_path(blob_root, sha256)
    blob_path.unlink()

    # Restore should fail
    with pytest.raises(NotFoundError):
        restore_attachment(db_session, journaler.id, attachment.id)

    # Row should still be tombstoned
    db_session.refresh(attachment)
    assert attachment.deleted_at is not None


def test_trashing_entry_does_not_tombstone_its_attachments(db_session: Session) -> None:
    """Trashing an entry leaves its attachments live."""
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, status=EntryStatus.published)

    jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 28
    a1 = add_attachment(db_session, journaler.id, entry.id, [jpeg])
    a2 = add_attachment(db_session, journaler.id, entry.id, [jpeg])

    # Trash the entry
    trash_entry_service(db_session, journaler.id, entry.id)

    # Attachments should still have deleted_at = None
    db_session.refresh(a1)
    db_session.refresh(a2)
    assert a1.deleted_at is None
    assert a2.deleted_at is None


# --- add_attachment: ordering, boundary, and stream-handling edge cases ---------------------


def test_add_attachment_cap_checked_before_sniffing_stream(db_session: Session) -> None:
    """The cap must be enforced before the stream is ever pulled from.

    A stream that raises the instant it is iterated proves `_live_count` is checked first:
    if the cap check ran after (or interleaved with) sniffing, this test would see the
    `RuntimeError` instead of `TooManyAttachmentsError`.
    """
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, status=EntryStatus.published)
    for i in range(MAX_ATTACHMENTS_PER_ENTRY):
        make_attachment(db_session, entry, position=i)
    db_session.commit()

    def untouched_stream() -> object:
        raise RuntimeError("must not be pulled once the cap is already hit")
        yield b""  # pragma: no cover - unreachable, only makes this a generator function

    with pytest.raises(TooManyAttachmentsError):
        add_attachment(db_session, journaler.id, entry.id, untouched_stream())


def test_add_attachment_cap_excludes_trashed_attachments(db_session: Session) -> None:
    """A trashed attachment frees a cap slot: live count, not row count, is what's bounded."""
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, status=EntryStatus.published)
    filler = [
        make_attachment(db_session, entry, position=i) for i in range(MAX_ATTACHMENTS_PER_ENTRY)
    ]
    db_session.commit()
    trash_attachment(db_session, journaler.id, filler[0].id)

    jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 28
    add_attachment(db_session, journaler.id, entry.id, [jpeg])

    live = list_for_entry(db_session, journaler.id, entry.id)
    assert len(live) == MAX_ATTACHMENTS_PER_ENTRY

    # And the cap bites again immediately: back at MAX_ATTACHMENTS_PER_ENTRY live rows.
    with pytest.raises(TooManyAttachmentsError):
        add_attachment(db_session, journaler.id, entry.id, [jpeg])


def test_add_attachment_refuses_empty_stream_without_writing_a_blob(db_session: Session) -> None:
    """An empty stream sniffs as unsupported before ever reaching `blobs.put_stream`."""
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, status=EntryStatus.published)

    with pytest.raises(UnsupportedMediaError):
        add_attachment(db_session, journaler.id, entry.id, [])

    assert list_for_entry(db_session, journaler.id, entry.id) == []


def test_add_attachment_accepts_file_shorter_than_the_sniff_buffer(
    db_session: Session, blob_root: Path
) -> None:
    """A file made of nothing but its magic bytes (well under MAX_SNIFF_BYTES) still sniffs
    and stores correctly."""
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, status=EntryStatus.published)

    minimal_jpeg = b"\xff\xd8\xff"
    attachment = add_attachment(db_session, journaler.id, entry.id, [minimal_jpeg])

    assert attachment.size_bytes == 3
    assert attachment.mime == "image/jpeg"
    assert blobs.exists(blob_root, attachment.sha256)


def test_add_attachment_reassembles_content_across_misaligned_chunk_boundaries(
    db_session: Session, blob_root: Path
) -> None:
    """`_sniff_head` buffers up to MAX_SNIFF_BYTES then re-yields the head plus the rest of
    the stream. Chunk sizes here (7 bytes) don't divide evenly into the 32-byte sniff buffer,
    so a bug that drops or duplicates a chunk at the buffer boundary would corrupt the hash
    or the stored bytes rather than merely misclassifying the file."""
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, status=EntryStatus.published)

    payload = b"\xff\xd8\xff\xe0" + bytes(range(96))
    chunk_size = 7
    assert 32 % chunk_size != 0
    chunks = [payload[i : i + chunk_size] for i in range(0, len(payload), chunk_size)]
    assert len(chunks) > 1

    attachment = add_attachment(db_session, journaler.id, entry.id, iter(chunks))

    assert attachment.size_bytes == len(payload)
    assert attachment.sha256 == hashlib.sha256(payload).hexdigest()
    stored_path = blobs.blob_path(blob_root, attachment.sha256)
    assert stored_path.read_bytes() == payload


# --- list_for_entry: include_trashed must not be usable as an oracle ------------------------


def test_list_for_entry_include_trashed_honoured_for_journaler_only(db_session: Session) -> None:
    """`include_trashed=True` shows the tombstoned row to the Journaler, but a Viewer with
    the same flag set gets the live-only view — the flag cannot be used to probe for a
    trashed attachment's existence from outside."""
    journaler = make_person(db_session)
    viewer = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(
        db_session, journal, status=EntryStatus.published, visibility=Visibility.custom
    )
    make_grant(db_session, journal, viewer, role=GrantRole.viewer)
    share_entry(db_session, entry, person=viewer)

    live = make_attachment(db_session, entry, position=0)
    to_trash = make_attachment(db_session, entry, position=1, sha256="b" * 64)
    db_session.commit()
    trash_attachment(db_session, journaler.id, to_trash.id)

    journaler_all = list_for_entry(db_session, journaler.id, entry.id, include_trashed=True)
    assert {a.id for a in journaler_all} == {live.id, to_trash.id}

    journaler_live_only = list_for_entry(db_session, journaler.id, entry.id)
    assert [a.id for a in journaler_live_only] == [live.id]

    viewer_result = list_for_entry(db_session, viewer.id, entry.id, include_trashed=True)
    assert [a.id for a in viewer_result] == [live.id]


# --- set_caption: previously untested -- idempotency, guards, and the null-clear path -------


def test_set_caption_updates_and_bumps_rev(db_session: Session) -> None:
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, status=EntryStatus.published)
    attachment = make_attachment(db_session, entry, caption=None)
    db_session.commit()
    rev_before = entry.rev

    updated = set_caption(db_session, journaler.id, attachment.id, "Grandma's garden")

    assert updated.caption == "Grandma's garden"
    db_session.refresh(entry)
    assert entry.rev > rev_before


def test_set_caption_same_value_is_a_noop(db_session: Session) -> None:
    """Re-sending the caption a file already carries must not burn a rev."""
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, status=EntryStatus.published)
    attachment = make_attachment(db_session, entry, caption="already here")
    db_session.commit()
    rev_before = entry.rev

    set_caption(db_session, journaler.id, attachment.id, "already here")

    db_session.refresh(entry)
    assert entry.rev == rev_before


def test_set_caption_can_clear_to_none(db_session: Session) -> None:
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, status=EntryStatus.published)
    attachment = make_attachment(db_session, entry, caption="temporary")
    db_session.commit()

    updated = set_caption(db_session, journaler.id, attachment.id, None)

    assert updated.caption is None


def test_set_caption_refuses_non_journaler(db_session: Session) -> None:
    journaler = make_person(db_session)
    viewer = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(
        db_session, journal, status=EntryStatus.published, visibility=Visibility.custom
    )
    make_grant(db_session, journal, viewer, role=GrantRole.viewer)
    share_entry(db_session, entry, person=viewer)
    attachment = make_attachment(db_session, entry)
    db_session.commit()

    with pytest.raises(ForbiddenError):
        set_caption(db_session, viewer.id, attachment.id, "not yours to caption")


def test_set_caption_refuses_on_trashed_entry(db_session: Session) -> None:
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, status=EntryStatus.published)
    attachment = make_attachment(db_session, entry)
    db_session.commit()
    trash_entry_service(db_session, journaler.id, entry.id)

    with pytest.raises(ConflictStateError):
        set_caption(db_session, journaler.id, attachment.id, "too late")


def test_set_caption_refuses_nonexistent_attachment(db_session: Session) -> None:
    journaler = make_person(db_session)
    make_journal(db_session, journaler)

    with pytest.raises(NotFoundError):
        set_caption(db_session, journaler.id, "does-not-exist", "x")


# --- trash_attachment / restore_attachment: idempotency and the write guard -----------------


def test_trash_attachment_is_idempotent(db_session: Session) -> None:
    """A second trash call on an already-trashed row must not burn another rev."""
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, status=EntryStatus.published)
    attachment = make_attachment(db_session, entry)
    db_session.commit()

    trash_attachment(db_session, journaler.id, attachment.id)
    db_session.refresh(entry)
    rev_after_first_trash = entry.rev

    trash_attachment(db_session, journaler.id, attachment.id)
    db_session.refresh(entry)
    assert entry.rev == rev_after_first_trash


def test_trash_attachment_refuses_non_journaler(db_session: Session) -> None:
    journaler = make_person(db_session)
    viewer = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(
        db_session, journal, status=EntryStatus.published, visibility=Visibility.custom
    )
    make_grant(db_session, journal, viewer, role=GrantRole.viewer)
    share_entry(db_session, entry, person=viewer)
    attachment = make_attachment(db_session, entry)
    db_session.commit()

    with pytest.raises(ForbiddenError):
        trash_attachment(db_session, viewer.id, attachment.id)


def test_restore_attachment_is_idempotent_when_already_live(db_session: Session) -> None:
    """Restoring a row that was never trashed is a no-op: no blob check, no rev bump."""
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, status=EntryStatus.published)
    attachment = make_attachment(db_session, entry)
    db_session.commit()
    rev_before = entry.rev

    result = restore_attachment(db_session, journaler.id, attachment.id)

    assert result.deleted_at is None
    db_session.refresh(entry)
    assert entry.rev == rev_before


def test_restore_attachment_refuses_non_journaler(db_session: Session) -> None:
    journaler = make_person(db_session)
    viewer = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(
        db_session, journal, status=EntryStatus.published, visibility=Visibility.custom
    )
    make_grant(db_session, journal, viewer, role=GrantRole.viewer)
    share_entry(db_session, entry, person=viewer)
    attachment = make_attachment(db_session, entry)
    db_session.commit()
    trash_attachment(db_session, journaler.id, attachment.id)

    with pytest.raises(ForbiddenError):
        restore_attachment(db_session, viewer.id, attachment.id)


def test_readable_attachment_refuses_nonexistent_id(db_session: Session) -> None:
    journaler = make_person(db_session)
    make_journal(db_session, journaler)

    with pytest.raises(NotFoundError):
        readable_attachment(db_session, journaler.id, "does-not-exist")


# --- add_attachment: client-minted id (idempotency) and duration ---------------------------

_JPEG = bytes([0xFF, 0xD8, 0xFF, 0xE0]) + bytes(28)


def _published_entry(db_session: Session) -> tuple[str, Entry]:
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    return journaler.id, make_entry(db_session, journal, status=EntryStatus.published)


def test_add_attachment_same_id_twice_returns_existing_without_reading(
    db_session: Session,
) -> None:
    person_id, entry = _published_entry(db_session)
    att_id = str(uuid.uuid4())
    first = add_attachment(db_session, person_id, entry.id, [_JPEG], attachment_id=att_id)

    def untouched_stream() -> Iterator[bytes]:
        raise RuntimeError("a duplicate upload must not read the stream")
        yield b""  # pragma: no cover

    second = add_attachment(
        db_session, person_id, entry.id, untouched_stream(), attachment_id=att_id
    )

    assert second.id == first.id == att_id
    assert db_session.query(Attachment).count() == 1


def test_add_attachment_same_id_other_entry_conflicts(db_session: Session) -> None:
    person_id, entry_a = _published_entry(db_session)
    journal = db_session.get(Journal, entry_a.journal_id)
    assert journal is not None
    entry_b = make_entry(db_session, journal, status=EntryStatus.published)
    att_id = str(uuid.uuid4())
    add_attachment(db_session, person_id, entry_a.id, [_JPEG], attachment_id=att_id)

    with pytest.raises(ConflictStateError):
        add_attachment(db_session, person_id, entry_b.id, [_JPEG], attachment_id=att_id)


def test_add_attachment_rejects_malformed_id(db_session: Session) -> None:
    person_id, entry = _published_entry(db_session)
    with pytest.raises(InvalidAttachmentIdError):
        add_attachment(db_session, person_id, entry.id, [_JPEG], attachment_id="not-a-uuid")


_CANONICAL = "0190a6e4-1c2d-7abc-8def-0123456789ab"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (_CANONICAL, True),
        (_CANONICAL.upper(), False),
        ("{" + _CANONICAL + "}", False),
        ("urn:uuid:" + _CANONICAL, False),
        (_CANONICAL.replace("-", ""), False),
        (" " + _CANONICAL, False),
        (_CANONICAL[:-2] + "\r\n", False),
        ("not-a-uuid", False),
        ("", False),
    ],
)
def test_is_canonical_uuid(value: str, expected: bool) -> None:
    assert is_canonical_uuid(value) is expected


def test_add_attachment_rejects_second_spelling_of_known_id(db_session: Session) -> None:
    # The bug this guards: an uppercase spelling parsed as the same UUID, missed the
    # idempotency lookup on the raw string, and inserted a duplicate row.
    person_id, entry = _published_entry(db_session)
    add_attachment(db_session, person_id, entry.id, [_JPEG], attachment_id=_CANONICAL)
    with pytest.raises(InvalidAttachmentIdError):
        add_attachment(db_session, person_id, entry.id, [_JPEG], attachment_id=_CANONICAL.upper())


def test_add_attachment_duration_out_of_range_dropped(db_session: Session) -> None:
    person_id, entry = _published_entry(db_session)
    bad = add_attachment(db_session, person_id, entry.id, [_JPEG], duration_ms=-5)
    good = add_attachment(db_session, person_id, entry.id, [_JPEG], duration_ms=1500)
    assert bad.duration_ms is None
    assert good.duration_ms == 1500
