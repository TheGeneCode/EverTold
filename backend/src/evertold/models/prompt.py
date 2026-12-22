"""Prompt domain: Prompt and the global ReservoirPrompt seed table."""

from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Any

import sqlalchemy as sa
from sqlalchemy import ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from evertold.models.base import Base, SyncMixin, UTCDateTime, enum_type, new_id

if TYPE_CHECKING:
    from evertold.models.people import Person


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
    # A fan-out parent: holds the template, is never offered, never sits in a pile, and is
    # hidden from every list. Its children point at it via `parent_prompt_id`, which is what
    # lets a later re-run of the same fan-out pick up siblings added since (phase 6).
    template = "template"


class PromptVisibility(StrEnum):
    """Who, besides the Journaler, may see a question.

    `private` — the asker and the Journaler alone. This is the column default, and it is the
    default deliberately: a reservoir draw, a Journaler's own composed question, a Steward's
    `compose_custom`, and every fan-out child must be invisible to Viewers, and a default of
    `private` guarantees that structurally instead of asking each creation path to remember.
    Only `prompts/service.py::compose_viewer_prompt` — the one door a *Viewer's* question goes
    through — passes `public`, and it is that function's parameter default, not the column's.

    Write-once. No update op, no PATCH field and no admin control accepts this, which is what
    lets `sync/pull.py::pull`'s prompt arm stay narrow and still tombstone correctly
    (see `plans/public-private-questions/strategy-public-private-questions.md`).
    """

    public = "public"
    private = "private"


class Prompt(SyncMixin, Base):
    __tablename__ = "prompt"

    journal_id: Mapped[str] = mapped_column(ForeignKey("journal.id"), nullable=False, index=True)
    author_person_id: Mapped[str | None] = mapped_column(ForeignKey("person.id"))
    # Who moved this prompt to the trash: the asker (withdraw) or the journal's writer (retire,
    # including a Steward's retire on their behalf). Decides who may bring it back.
    # Null while live, and on rows trashed before this column existed (nobody may restore those
    # through the asker's withdraw toggle).
    deleted_by_person_id: Mapped[str | None] = mapped_column(ForeignKey("person.id"))
    # Read-only, `selectin`-batched: the Journaler's pile renders "From Ruth" on every custom
    # and follow-up question, so the join happens on every pile read.
    author: Mapped["Person | None"] = relationship(
        "Person", viewonly=True, lazy="selectin", foreign_keys=[author_person_id]
    )
    source: Mapped[PromptSource] = mapped_column(enum_type(PromptSource), nullable=False)
    template_text: Mapped[str] = mapped_column(Text, nullable=False)
    rendered_text: Mapped[str] = mapped_column(Text, nullable=False)
    category: Mapped[str | None] = mapped_column(String)
    parent_prompt_id: Mapped[str | None] = mapped_column(ForeignKey("prompt.id"))
    # Real FK: the entry<->prompt cycle was broken on the entry side.
    about_entry_id: Mapped[str | None] = mapped_column(ForeignKey("entry.id"))
    # One shared question asked of several Journalers: every prompt it created carries the same
    # id. Write-once, set only at creation (`prompts/composition.py`). Not a FK — a group has no
    # row of its own.
    telling_group_id: Mapped[str | None] = mapped_column(String(36), index=True)
    # Which reservoir prompt this was drawn from, if any. A real FK: reservoir_prompt closes
    # no reference cycle (unlike answered_prompt_id), so SQLite can express it. Drives the
    # draw's no-repeat exclusion and phase-7 era math.
    reservoir_prompt_id: Mapped[str | None] = mapped_column(
        ForeignKey("reservoir_prompt.id"), index=True
    )
    # The life fact this fan-out instance is *about*. Null for every non-fan-out prompt.
    source_fact_id: Mapped[str | None] = mapped_column(ForeignKey("life_fact.id"), index=True)
    # Provenance for the frozen `rendered_text`: which facts fed it, and what the engine
    # could not resolve. Kept so a Steward can answer "why does this question say Dayton?"
    # years later, and so a future re-render can be reasoned about. Shape:
    # {"fact_ids": [...], "missing": [...], "era": [1955, 1961] | None, "engine": 1}
    render_context: Mapped[dict[str, Any]] = mapped_column(sa.JSON, nullable=False, default=dict)
    state: Mapped[PromptState] = mapped_column(
        enum_type(PromptState),
        nullable=False,
        default=PromptState.pile,
    )
    visibility: Mapped[PromptVisibility] = mapped_column(
        enum_type(PromptVisibility),
        nullable=False,
        default=PromptVisibility.private,
    )
    snooze_until: Mapped[datetime | None] = mapped_column(UTCDateTime)
    offered_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    position: Mapped[int] = mapped_column(nullable=False, default=0)

    @property
    def author_display_name(self) -> str | None:
        """Who asked this, or None for a reservoir question nobody wrote.

        The Journaler is shown this ("From Ruth: …") so a question from family reads as a
        person reaching out rather than as the app producing more work.
        """
        return self.author.display_name if self.author is not None else None

    @property
    def author_is_steward(self) -> bool:
        """Whether the asker is a Steward rather than a family member.

        `journals/answer_audience.py::audience_for_answer` and its client-side mirror
        (`answerAudience.ts`) both need this: a Steward's `compose_custom` question is
        administrative, not a family member reaching out privately, so answering one must
        not narrow the entry to a Steward who typically holds no `Grant` on the journal at
        all — that would leave the answer readable by nobody but the Journaler.
        """
        return self.author.is_steward if self.author is not None else False


class ReservoirPrompt(Base):
    """Global seed prompts: not journal-scoped and not synced to clients."""

    __tablename__ = "reservoir_prompt"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    category: Mapped[str] = mapped_column(String, nullable=False)
    era_min_age: Mapped[int | None] = mapped_column()
    era_max_age: Mapped[int | None] = mapped_column()
    requires_facts: Mapped[list[Any]] = mapped_column(sa.JSON, nullable=False, default=list)
