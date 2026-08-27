"""Model, settings, and relationship tests for attachments."""

from datetime import UTC, datetime
from pathlib import Path

import pytest
from factories import make_attachment, make_entry, make_journal, make_person
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from evertold.attachments.blobs import is_valid_digest
from evertold.config import Settings
from evertold.models import Attachment, AttachmentKind, Entry
from evertold.sync.revision import soft_delete


def test_attachment_root_defaults_inside_data_dir(tmp_path: Path) -> None:
    """Unset attachments_dir defaults to data_dir / 'attachments'."""
    settings = Settings(data_dir=tmp_path)

    assert settings.attachment_root == tmp_path / "attachments"


def test_blank_attachments_dir_env_is_unset(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Blank EVERTOLD_ATTACHMENTS_DIR is treated as unset."""
    monkeypatch.setenv("EVERTOLD_ATTACHMENTS_DIR", "")
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path))
    # Clear cache so next Settings() reads the env vars
    from evertold.config import get_settings

    get_settings.cache_clear()
    try:
        settings = Settings()
        assert settings.attachments_dir is None
        assert settings.attachment_root == tmp_path / "attachments"
    finally:
        get_settings.cache_clear()


def test_entry_attachments_excludes_tombstoned(db_session: Session) -> None:
    """Entry.attachments relationship excludes soft-deleted attachments."""
    person = make_person(db_session)
    journal = make_journal(db_session, person)
    entry = make_entry(db_session, journal)

    # Create two attachments
    attach1 = make_attachment(db_session, entry, position=0)
    attach2 = make_attachment(db_session, entry, position=1)
    db_session.commit()

    # Soft-delete one
    soft_delete(attach2)
    db_session.commit()

    # Expire the entry so it reloads from db
    db_session.expire_all()
    entry = db_session.get(Entry, entry.id)

    assert len(entry.attachments) == 1
    assert entry.attachments[0].id == attach1.id


def test_entry_attachments_ordered_by_position(db_session: Session) -> None:
    """Entry.attachments are ordered by position, then created_at."""
    person = make_person(db_session)
    journal = make_journal(db_session, person)
    entry = make_entry(db_session, journal)

    # Create with positions out of order
    make_attachment(db_session, entry, position=2)
    make_attachment(db_session, entry, position=0)
    make_attachment(db_session, entry, position=1)
    db_session.commit()

    db_session.expire_all()
    entry = db_session.get(Entry, entry.id)

    positions = [a.position for a in entry.attachments]
    assert positions == [0, 1, 2]


def test_attachment_rejects_zero_size(db_session: Session) -> None:
    """Attachment with size_bytes=0 violates the CHECK constraint."""
    person = make_person(db_session)
    journal = make_journal(db_session, person)
    entry = make_entry(db_session, journal)

    with pytest.raises(IntegrityError):
        make_attachment(db_session, entry, size_bytes=0)


def test_attachment_write_stamps_rev(db_session: Session) -> None:
    """Attachment gets rev > 0 and aware-UTC updated_at on flush."""
    person = make_person(db_session)
    journal = make_journal(db_session, person)
    entry = make_entry(db_session, journal)

    attachment = make_attachment(db_session, entry)

    assert attachment.rev > 0
    assert attachment.updated_at.tzinfo is UTC


def test_attachment_rejects_negative_size(db_session: Session) -> None:
    """`size_bytes > 0` must reject negative values too, not just zero."""
    person = make_person(db_session)
    journal = make_journal(db_session, person)
    entry = make_entry(db_session, journal)

    with pytest.raises(IntegrityError):
        make_attachment(db_session, entry, size_bytes=-1)


@pytest.mark.parametrize("length", [63, 65])
def test_attachment_sha256_length_boundary_violates_check(
    db_session: Session, length: int
) -> None:
    """`length(sha256) = 64` must reject both just-under and just-over, not only obviously
    wrong lengths."""
    person = make_person(db_session)
    journal = make_journal(db_session, person)
    entry = make_entry(db_session, journal)

    with pytest.raises(IntegrityError):
        make_attachment(db_session, entry, sha256="a" * length)


def test_attachment_sha256_check_allows_non_hex_64_chars(db_session: Session) -> None:
    """Pins a real gap between the DB-layer guard and the blob store's own validation: the
    CHECK constraint only enforces `length(sha256) = 64`, not hex-ness, so a row can pass it
    while holding a digest `blobs.is_valid_digest`/`blob_path` would refuse outright (e.g.
    uppercase). This is not asserted as correct -- it documents behavior a future write path
    must close by validating with `is_valid_digest` before insert, not rely on the CHECK."""
    person = make_person(db_session)
    journal = make_journal(db_session, person)
    entry = make_entry(db_session, journal)
    non_hex_64 = "Z" * 64

    attachment = make_attachment(db_session, entry, sha256=non_hex_64)

    assert attachment.sha256 == non_hex_64
    assert not is_valid_digest(attachment.sha256)


def test_attachment_rejects_unknown_entry_id(db_session: Session) -> None:
    """The FK to `entry.id` is enforced (PRAGMA foreign_keys=ON in tests) -- an attachment
    can't point at an entry that doesn't exist."""
    attachment = Attachment(
        entry_id="not-a-real-entry-id",
        kind=AttachmentKind.photo,
        sha256="a" * 64,
        mime="image/jpeg",
        size_bytes=1,
        position=0,
    )
    db_session.add(attachment)

    with pytest.raises(IntegrityError):
        db_session.flush()


def test_entry_attachments_empty_when_none(db_session: Session) -> None:
    """Baseline: an entry with no attachments returns an empty list, not None or an error."""
    person = make_person(db_session)
    journal = make_journal(db_session, person)
    entry = make_entry(db_session, journal)
    db_session.commit()

    db_session.expire_all()
    entry = db_session.get(Entry, entry.id)

    assert entry.attachments == []


def test_entry_attachments_scoped_to_own_entry_not_leaked(db_session: Session) -> None:
    """Two entries in the same journal, each with an attachment: querying one entry's
    `attachments` must never include the other's row."""
    person = make_person(db_session)
    journal = make_journal(db_session, person)
    entry_a = make_entry(db_session, journal)
    entry_b = make_entry(db_session, journal)

    attach_a = make_attachment(db_session, entry_a, position=0)
    attach_b = make_attachment(db_session, entry_b, position=0)
    db_session.commit()

    db_session.expire_all()
    reloaded_a = db_session.get(Entry, entry_a.id)
    reloaded_b = db_session.get(Entry, entry_b.id)

    assert [a.id for a in reloaded_a.attachments] == [attach_a.id]
    assert [a.id for a in reloaded_b.attachments] == [attach_b.id]


def test_entry_attachments_ties_on_position_break_by_created_at(db_session: Session) -> None:
    """Two attachments sharing a `position` must still sort deterministically: the index and
    `order_by` are `(position, created_at)`, so `created_at` is the tiebreak."""
    person = make_person(db_session)
    journal = make_journal(db_session, person)
    entry = make_entry(db_session, journal)

    earlier = make_attachment(db_session, entry, position=0)
    later = make_attachment(db_session, entry, position=0)
    db_session.commit()

    # Force an identical-position tie with distinguishable timestamps -- real traffic can
    # produce same-position rows (e.g. a batch insert) even though the factory calls above
    # already got distinct auto-stamped created_at values.
    earlier.created_at = datetime(2020, 1, 1, tzinfo=UTC)
    later.created_at = datetime(2020, 1, 2, tzinfo=UTC)
    db_session.commit()

    db_session.expire_all()
    entry = db_session.get(Entry, entry.id)

    assert [a.id for a in entry.attachments] == [earlier.id, later.id]
