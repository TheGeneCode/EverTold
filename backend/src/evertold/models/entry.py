"""Entry domain: Entry and EntryShare."""

from datetime import date
from enum import StrEnum
from typing import TYPE_CHECKING

import sqlalchemy as sa
from sqlalchemy import CheckConstraint, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from evertold.models.base import Base, SyncMixin, enum_type, new_id

if TYPE_CHECKING:
    from evertold.models.attachment import Attachment
    from evertold.models.prompt import Prompt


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

    __table_args__ = (
        # Serves the `order="written"` entry list page (journals/service.py::list_entries).
        # Migration a4f21c7b9e03.
        sa.Index("ix_entry_journal_created", "journal_id", "created_at", "id"),
    )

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
    # Copied from the answered prompt at creation, never accepted from a client and never
    # patched (`journals/service.py::_PATCHABLE_FIELDS` excludes it, as it excludes
    # `answered_prompt_id`). Entries sharing it are tellings of one memory; readers find them
    # only among entries `visible_entry_filter` already lets them read.
    telling_group_id: Mapped[str | None] = mapped_column(String(36), index=True)
    # Read-only join over a deliberately-unconstrained column. `answered_prompt_id` carries no
    # ForeignKey (the entry -> prompt -> entry cycle is broken on this side), so the join
    # condition and the `foreign()` annotation have to be spelled out: without `foreign()`
    # SQLAlchemy cannot tell which side is the many, and the mapper fails at configure time.
    # A string `primaryjoin` is evaluated lazily against the class registry, so no import of
    # Prompt is needed at module load. `viewonly` because the entry service owns this link and
    # writes it as a plain string; `selectin` so a list of 200 entries costs one extra query,
    # not 200.
    #
    # The join is scoped to the entry's own journal (`Entry.journal_id == Prompt.journal_id`),
    # not `Prompt.id` alone. Because the column has no FK, a forged or corrupted
    # `answered_prompt_id` could otherwise name a prompt in a *different* journal, and this
    # denormalised link would leak that journal's rendered question to a Viewer who holds no
    # grant on it. `create_entry` guards the write path, but a Viewer read must not depend on
    # every write path being correct forever — same defense-in-depth reasoning as the
    # journal-scoped audience checks in `journals/visibility.py`.
    answered_prompt: Mapped["Prompt | None"] = relationship(
        "Prompt",
        primaryjoin=(
            "and_(foreign(Entry.answered_prompt_id) == Prompt.id, "
            "Entry.journal_id == Prompt.journal_id)"
        ),
        viewonly=True,
        lazy="selectin",
    )
    # Live attachments only. The `deleted_at IS NULL` leg in the join is load-bearing and is
    # the reason attachments need no sync arm of their own: `api/schemas/entries.py::EntryOut`
    # serialises this collection, so a trashed attachment simply stops appearing in the
    # entry's array, the client's `bulkPut` of the entry replaces that array wholesale, and
    # the disappearance IS the tombstone. Sending tombstoned rows instead would mean either a
    # fifth `pull` arm with its own tombstone list, or leaking a removed photo's filename to
    # every Viewer of the entry.
    #
    # `viewonly` because `attachments/service.py` owns every write and calls
    # `sync/revision.py::touch(entry)` itself; `selectin` so a 200-entry pull page costs one
    # extra query rather than 200. A string `primaryjoin` is evaluated lazily against the
    # class registry, so no runtime import of Attachment is needed — same pattern as
    # `answered_prompt` above.
    attachments: Mapped[list["Attachment"]] = relationship(
        "Attachment",
        primaryjoin="and_(Attachment.entry_id == Entry.id, Attachment.deleted_at.is_(None))",
        order_by="(Attachment.position, Attachment.created_at)",
        viewonly=True,
        lazy="selectin",
    )
    conflict_of_entry_id: Mapped[str | None] = mapped_column(ForeignKey("entry.id"))

    @property
    def answered_prompt_text(self) -> str | None:
        """The finished question this entry answers, for a reader who has no prompt rows.

        Prompts pull Journaler-only, so a Viewer never mirrors the reservoir question that
        sparked an entry — denormalising the one string onto the entry payload is what lets
        the reading view show it as context. `rendered_text`, never `template_text`: nobody
        should be shown a raw `{hometown}`.
        """
        return self.answered_prompt.rendered_text if self.answered_prompt is not None else None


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
