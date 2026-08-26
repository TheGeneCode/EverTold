"""Schemas for entry reactions."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class ReactionIn(BaseModel):
    """One reaction intent: this emoji, on or off.

    One request shape for both directions rather than a POST and a DELETE, so the REST path and
    the sync outbox's single `set` op carry the identical payload (see
    `plans/entry-reactions/strategy-entry-reactions.md` — the one-verb decision is what makes
    the client's outbox coalescing correct).
    """

    # Length is a cheap outer bound; `reactions.emoji.is_emoji` is the real gate.
    emoji: str = Field(min_length=1, max_length=64)
    on: bool = True


class ReactionOut(BaseModel):
    """One reaction, ready to render as a sentence.

    `label` is the whole reason this schema is not just the columns: a Journaler is never shown
    a bare emoji, so "a heart" travels with the ❤️ and the client — which has no Unicode name
    table and may be offline — renders "⟨name⟩ sent a heart ❤️" from what it was given.
    `label` is null for a sequence nobody can name; the copy layer says "something".
    """

    model_config = ConfigDict(from_attributes=True)

    id: str
    entry_id: str
    person_id: str
    person_display_name: str | None
    emoji: str
    label: str | None
    rev: int
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None
