"""Prompt domain: Prompt and the global ReservoirPrompt seed table."""

from datetime import datetime
from enum import StrEnum
from typing import Any

import sqlalchemy as sa
from sqlalchemy import ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from evertold.models.base import Base, SyncMixin, UTCDateTime, enum_type, new_id


class PromptSource(StrEnum):
    reservoir = "reservoir"
    custom = "custom"
    followup = "followup"


class PromptState(StrEnum):
    pile = "pile"
    offered = "offered"
    answered = "answered"
    skipped = "skipped"
    snoozed = "snoozed"


class Prompt(SyncMixin, Base):
    __tablename__ = "prompt"

    journal_id: Mapped[str] = mapped_column(ForeignKey("journal.id"), nullable=False, index=True)
    author_person_id: Mapped[str | None] = mapped_column(ForeignKey("person.id"))
    source: Mapped[PromptSource] = mapped_column(enum_type(PromptSource), nullable=False)
    template_text: Mapped[str] = mapped_column(Text, nullable=False)
    rendered_text: Mapped[str] = mapped_column(Text, nullable=False)
    category: Mapped[str | None] = mapped_column(String)
    parent_prompt_id: Mapped[str | None] = mapped_column(ForeignKey("prompt.id"))
    # Real FK: the entry<->prompt cycle was broken on the entry side.
    about_entry_id: Mapped[str | None] = mapped_column(ForeignKey("entry.id"))
    # Which reservoir prompt this was drawn from, if any. A real FK: reservoir_prompt closes
    # no reference cycle (unlike answered_prompt_id), so SQLite can express it. Drives the
    # draw's no-repeat exclusion and phase-7 era math.
    reservoir_prompt_id: Mapped[str | None] = mapped_column(
        ForeignKey("reservoir_prompt.id"), index=True
    )
    state: Mapped[PromptState] = mapped_column(
        enum_type(PromptState),
        nullable=False,
        default=PromptState.pile,
    )
    snooze_until: Mapped[datetime | None] = mapped_column(UTCDateTime)
    offered_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    position: Mapped[int] = mapped_column(nullable=False, default=0)


class ReservoirPrompt(Base):
    """Global seed prompts: not journal-scoped and not synced to clients."""

    __tablename__ = "reservoir_prompt"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    category: Mapped[str] = mapped_column(String, nullable=False)
    era_min_age: Mapped[int | None] = mapped_column()
    era_max_age: Mapped[int | None] = mapped_column()
    requires_facts: Mapped[list[Any]] = mapped_column(sa.JSON, nullable=False, default=list)
