"""Reaction domain: one emoji one person left on one entry."""

from typing import TYPE_CHECKING

import sqlalchemy as sa
from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from evertold.models.base import Base, SyncMixin
from evertold.reactions.emoji import describe

if TYPE_CHECKING:
    from evertold.models.people import Person


class Reaction(SyncMixin, Base):
    """One emoji, from one person, on one entry.

    A family member may leave several (a heart *and* a hug); they may not leave the same one
    twice, which is what the UNIQUE index below is for.
    """

    __tablename__ = "reaction"
    # Named explicitly to match the migration's `create_index` calls exactly — the model↔
    # migration drift check (`test_migrations.py::test_migration_matches_metadata`) compares
    # index names, not just column sets (same reason as `models/misc.py::EmailJob`).
    #
    # The unique index deliberately spans tombstones: `deleted_at` is not in it, so an
    # un-reacted row still occupies its triple. That is what makes re-reacting a *restore*
    # rather than an insert — see `reactions/service.py::set_reaction` — and it is also what
    # keeps the sync stream sane, because the same id transitions live→tombstone→live and
    # every client already knows how to apply that.
    __table_args__ = (
        sa.Index("ix_reaction_entry_person_emoji", "entry_id", "person_id", "emoji", unique=True),
    )

    entry_id: Mapped[str] = mapped_column(ForeignKey("entry.id"), nullable=False, index=True)
    person_id: Mapped[str] = mapped_column(ForeignKey("person.id"), nullable=False, index=True)
    # 64 chars is eight codepoints of headroom over `emoji.MAX_CODEPOINTS`; the real gate is
    # `is_emoji`, and the column width is only here so a bug cannot store a paragraph.
    emoji: Mapped[str] = mapped_column(String(64), nullable=False)
    # Read-only, `selectin`-batched: every reaction is rendered as "⟨name⟩ sent …", so the
    # join happens on every read. Same shape and same reason as `Prompt.author`.
    person: Mapped["Person"] = relationship("Person", viewonly=True, lazy="selectin")

    @property
    def person_display_name(self) -> str | None:
        """Who sent this. Nullable only because a `selectin` load can be skipped in a unit test."""
        return self.person.display_name if self.person is not None else None

    @property
    def label(self) -> str | None:
        """What this emoji is called, in words. None when it cannot be named.

        A property rather than a column, exactly like `Entry.answered_prompt_text`: it is
        derived, it travels on the wire because the client cannot recompute it, and storing it
        would freeze today's wording into rows a better `describe` should be free to improve.
        """
        return describe(self.emoji)
