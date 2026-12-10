"""Attachment domain: one file hanging off one entry.

The row is metadata only. The bytes live in the content-addressed store
(`evertold/attachments/blobs.py`) under `sha256`, which several rows may legitimately share —
the same photo attached to two entries, or an archive re-imported over rows that already have
it. That is why `sha256` is indexed but not unique, and why deleting a row never implies
deleting a file.
"""

from datetime import datetime
from enum import StrEnum

import sqlalchemy as sa
from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from evertold.models.base import Base, SyncMixin, UTCDateTime, enum_type


class AttachmentKind(StrEnum):
    photo = "photo"
    audio = "audio"


class TranscriptStatus(StrEnum):
    none = "none"  # not a recording, or transcription was off at upload
    pending = "pending"
    done = "done"
    failed = "failed"


class TranscriptSource(StrEnum):
    machine = "machine"
    journaler = "journaler"


class Attachment(SyncMixin, Base):
    """One photo or one voice recording, attached to one entry.

    A `SyncMixin` row even though `sync/service.py::pull` never pages it directly: the mixin's
    `created_at`/`updated_at`/`deleted_at` are exactly the columns this needs, and every write
    here calls `sync/revision.py::touch` on the parent *entry* so the entry's `rev` is what
    moves a client's cursor. `Attachment.rev` is therefore stamped and currently unread —
    deliberate headroom if attachments ever need their own pull arm, not an oversight.
    """

    __tablename__ = "attachment"
    # Index names are spelled explicitly to match the migration's `create_index` calls, which
    # `test_migrations.py::test_migration_matches_metadata` compares by name (same reason as
    # `models/reaction.py`).
    __table_args__ = (
        sa.Index("ix_attachment_entry_position", "entry_id", "position", "created_at"),
        CheckConstraint("size_bytes > 0", name="attachment_size_positive"),
        CheckConstraint("length(sha256) = 64", name="attachment_sha256_len"),
        sa.Index("ix_attachment_transcript_status", "transcript_status", "created_at"),
    )

    entry_id: Mapped[str] = mapped_column(ForeignKey("entry.id"), nullable=False, index=True)
    kind: Mapped[AttachmentKind] = mapped_column(enum_type(AttachmentKind), nullable=False)
    # Indexed but NOT unique: content-addressing means several rows share one blob on purpose.
    # The index is what makes the integrity report and the export's media-member set cheap.
    sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    # The *sniffed* type, never the one the client declared — see `attachments/mime.py`.
    mime: Mapped[str] = mapped_column(String(128), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    # What the file was called on the device it came from. Shown when offering a download and
    # kept in the export; never used to build a path.
    original_filename: Mapped[str | None] = mapped_column(String(255))
    # A photo caption, or a title for a voice note. The elder's own words about the file.
    # Indexed by `attachment_fts` together with `transcript` (add_caption_to_attachment_fts
    # migration).
    caption: Mapped[str | None] = mapped_column(String(2000))
    # Ordering within one entry. Ties break on created_at, per the index above.
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    width: Mapped[int | None] = mapped_column(Integer)
    height: Mapped[int | None] = mapped_column(Integer)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    # Written by the worker (`attachments/transcripts.py::complete`) or the Journaler
    # (`set_transcript`); never written into `Entry.body` by the server — see the voice-capture
    # strategy, "Where the transcript lands". Indexed by `attachment_fts` together with `caption`
    # (add_attachment_fts, then add_caption_to_attachment_fts migrations).
    transcript: Mapped[str | None] = mapped_column(Text)
    transcript_status: Mapped[TranscriptStatus] = mapped_column(
        enum_type(TranscriptStatus),
        nullable=False,
        default=TranscriptStatus.none,
        server_default="none",
    )
    transcript_source: Mapped[TranscriptSource | None] = mapped_column(enum_type(TranscriptSource))
    transcript_attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    transcript_lease_id: Mapped[str | None] = mapped_column(String(36))
    transcript_lease_expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
