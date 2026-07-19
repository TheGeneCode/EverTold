"""Entry domain: Entry and EntryShare."""

from datetime import date
from enum import StrEnum

import sqlalchemy as sa
from sqlalchemy import CheckConstraint, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from evertold.models.base import Base, SyncMixin, enum_type, new_id


class EntryStatus(StrEnum):
    draft = "draft"
    published = "published"


class Visibility(StrEnum):
    standing = "standing"
    private = "private"
    custom = "custom"


class OccurredPrecision(StrEnum):
    exact = "exact"
    year = "year"
    range = "range"
    era = "era"
    unknown = "unknown"


class Entry(SyncMixin, Base):
    __tablename__ = "entry"

    journal_id: Mapped[str] = mapped_column(ForeignKey("journal.id"), nullable=False, index=True)
    title: Mapped[str | None] = mapped_column(String)
    # Plain text in v1 (see docs/ARCHITECTURE.md); rich text is deliberately deferred.
    body: Mapped[str] = mapped_column(Text, nullable=False, default="")
    status: Mapped[EntryStatus] = mapped_column(
        enum_type(EntryStatus),
        nullable=False,
        default=EntryStatus.draft,
    )
    visibility: Mapped[Visibility] = mapped_column(
        enum_type(Visibility),
        nullable=False,
        default=Visibility.standing,
    )
    occurred_precision: Mapped[OccurredPrecision] = mapped_column(
        enum_type(OccurredPrecision),
        nullable=False,
        default=OccurredPrecision.unknown,
    )
    occurred_start: Mapped[date | None] = mapped_column(sa.Date)
    occurred_end: Mapped[date | None] = mapped_column(sa.Date)
    era_label: Mapped[str | None] = mapped_column(String)
    # Deliberately NOT a ForeignKey: entry -> prompt -> entry is a cycle (prompt has a
    # real about_entry_id FK), and SQLite cannot add constraints after create. Same
    # rationale as journal.default_audience_id; the service layer validates it.
    answered_prompt_id: Mapped[str | None] = mapped_column(String(36))
    conflict_of_entry_id: Mapped[str | None] = mapped_column(ForeignKey("entry.id"))


class EntryShare(Base):
    __tablename__ = "entry_share"
    # Exactly one target per row, mirroring ARCHITECTURE.md's `audience_id? XOR person_id?`.
    __table_args__ = (
        CheckConstraint("(audience_id IS NULL) != (person_id IS NULL)", name="entry_share_xor"),
    )

    # Surrogate pk: a composite pk over nullable columns is illegal in SQLite.
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    entry_id: Mapped[str] = mapped_column(ForeignKey("entry.id"), nullable=False, index=True)
    audience_id: Mapped[str | None] = mapped_column(ForeignKey("audience.id"))
    person_id: Mapped[str | None] = mapped_column(ForeignKey("person.id"))
