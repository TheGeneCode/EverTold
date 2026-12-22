"""Schemas for prompts: the pile, composing, template fan-out and Viewer asks."""

from collections.abc import Sequence
from datetime import datetime
from typing import TYPE_CHECKING, Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from evertold.models import PromptSource, PromptState, PromptVisibility
from evertold.prompts.tellings import MAX_SHARED_RECIPIENTS

if TYPE_CHECKING:
    # Type-only: schemas describe the wire, and importing a domain service at runtime would
    # invert that layering (every router imports schemas, not the other way round).
    from evertold.models import Prompt
    from evertold.paging import Page
    from evertold.prompts.service import Ask, FanoutPreview


class PromptOut(BaseModel):
    """A prompt as a Journaler sees it — today's question, or a drawn one.

    Carries the sync columns (`rev`, timestamps, `deleted_at`) so a prompt drawn on demand
    lands in the client mirror the same way a synced one does.
    """

    model_config = ConfigDict(from_attributes=True)

    id: str
    journal_id: str
    source: PromptSource
    template_text: str
    rendered_text: str
    category: str | None
    # Who asked. Null for a reservoir draw. The Journaler's pile renders "From Ruth: …" from
    # this, which is what makes a family question read as a person rather than as more work.
    author_person_id: str | None
    author_display_name: str | None
    # Whether the asker is a Steward rather than a family member -- see
    # `journals/answer_audience.py::audience_for_answer` and its client-side mirror.
    author_is_steward: bool
    state: PromptState
    # Who else may see this question. Write-once; see models/prompt.py.
    visibility: PromptVisibility
    snooze_until: datetime | None
    offered_at: datetime | None
    position: int
    about_entry_id: str | None
    # Shared-question link; see models/prompt.py. An opaque id, safe for every reader.
    telling_group_id: str | None = None
    # Display names of the other Journalers this same question went to, for the journal's writer
    # only. `None` = not disclosed to you. Filled only by `api/prompt_out.py::prompts_out`; any
    # path calling `model_validate` directly fails closed.
    also_asked_names: list[str] | None = None
    reservoir_prompt_id: str | None
    # Fan-out provenance (phase 5/6): the template row this question was expanded from, the
    # life fact it is *about*, and the frozen record of what fed its `rendered_text`. All
    # three are null/empty for an ordinary composed or drawn question.
    parent_prompt_id: str | None
    source_fact_id: str | None
    render_context: dict[str, Any]
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None
    rev: int

    @classmethod
    def for_reader(
        cls, prompt: "Prompt", *, sees_facts: bool, also_asked: list[str] | None = None
    ) -> "PromptOut":
        """Serialise for a caller who may not be the Journaler.

        `rendered_text`/`render_context` are rendered from the Journaler's confirmed life facts,
        which are Journaler-only (`api/facts.py`). Anyone else gets the words as typed
        (`template_text`) and no provenance — a Viewer typing `{name}` must not read facts
        back out of the response. `also_asked` is attached only for the writer (`sees_facts`);
        a non-writer's copy keeps `also_asked_names=None` whatever is passed.
        """
        out = cls.model_validate(prompt)
        if sees_facts:
            return out.model_copy(update={"also_asked_names": also_asked})
        return out.model_copy(update={"rendered_text": out.template_text, "render_context": {}})


def _strip_required_text(value: str) -> str:
    """A question's text, stripped, must still have words in it.

    Runs *after* `min_length` (Pydantic v2 `mode="after"` default), so `""` is caught by the
    length bound and `"   "` here. Shared by every composer input — the plain compose, the
    fan-out preview, and the fan-out queue all enforce one rule, not three copies of it.
    """
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("A question needs some words in it.")
    return cleaned


class PromptComposeIn(BaseModel):
    """A question a Steward writes into someone else's journal (admin path).

    `min_length=1` is enforced *after* stripping, so a whitespace-only question is a 422
    rather than a blank row an elder would be shown and could not answer.
    """

    text: str = Field(min_length=1, max_length=280)

    _strip = field_validator("text")(_strip_required_text)


class ViewerAskIn(BaseModel):
    """A question a family member is asking. Same 1–280 bound as every other composer input.

    `about_entry_id` is what makes it a follow-up; the server derives `source` from its
    presence rather than accepting a claimed one, and validates that the entry is one the
    asker may actually see.
    """

    text: str = Field(min_length=1, max_length=280)
    about_entry_id: str | None = None
    # Public by default: the asker's composer states the choice in plain words while they
    # type, and public is the only default that stops duplicate questions. Immutable once
    # sent — there is no PATCH for this.
    visibility: PromptVisibility = PromptVisibility.public
    # Client-minted, shared by every recipient of one shared question. Validated as a UUID
    # here; who may reuse it is `require_joinable_group`'s call.
    telling_group_id: UUID | None = None

    _strip = field_validator("text")(_strip_required_text)


class SharedQuestionIn(BaseModel):
    """One question for several journals at once (Steward). Same 1–280 rule as every composer."""

    text: str = Field(min_length=1, max_length=280)
    journal_ids: list[str] = Field(min_length=2, max_length=MAX_SHARED_RECIPIENTS)

    _strip = field_validator("text")(_strip_required_text)

    @field_validator("journal_ids")
    @classmethod
    def _distinct(cls, value: list[str]) -> list[str]:
        if len(set(value)) != len(value):
            raise ValueError("Each person can only be asked once.")
        return value


class SharedQuestionOut(BaseModel):
    prompts: list[PromptOut]


class AskOut(BaseModel):
    """One question the caller asked, as they see it.

    `answered` is false whenever the answer is not readable by this caller — including when
    an answer exists but its visibility excludes them. There is deliberately no third state
    for "answered privately": that would be the leak itself.
    """

    id: str
    journal_id: str
    journal_title: str
    journaler_display_name: str
    rendered_text: str
    source: PromptSource
    state: PromptState
    about_entry_id: str | None
    answered: bool
    answer_entry_id: str | None
    answer_entry_title: str | None
    created_at: datetime

    @classmethod
    def from_ask(cls, ask: "Ask") -> "AskOut":
        return cls(
            id=ask.prompt.id,
            journal_id=ask.prompt.journal_id,
            journal_title=ask.journal_title,
            journaler_display_name=ask.journaler_display_name,
            # The asker's own words, never a fact-rendered version.
            rendered_text=ask.prompt.template_text,
            source=ask.prompt.source,
            state=ask.prompt.state,
            about_entry_id=ask.prompt.about_entry_id,
            answered=ask.answer_entry_id is not None,
            answer_entry_id=ask.answer_entry_id,
            answer_entry_title=ask.answer_entry_title,
            created_at=ask.prompt.created_at,
        )


class PromptPageOut(BaseModel):
    """One page of a journal's prompts, plus whether more follow."""

    items: list[PromptOut]
    has_more: bool
    next_offset: int | None

    @classmethod
    def from_page(cls, page: "Page[Prompt]") -> "PromptPageOut":
        return cls(
            items=[PromptOut.model_validate(prompt) for prompt in page.items],
            has_more=page.has_more,
            next_offset=page.next_offset,
        )


class AskPageOut(BaseModel):
    """One page of the questions a person has asked."""

    items: list[AskOut]
    has_more: bool
    next_offset: int | None

    @classmethod
    def from_page(cls, page: "Page[Ask]") -> "AskPageOut":
        return cls(
            items=[AskOut.from_ask(ask) for ask in page.items],
            has_more=page.has_more,
            next_offset=page.next_offset,
        )


class PromptReorderIn(BaseModel):
    # `ge=0`: positions are an ordering within the custom pile, and a negative one would sort
    # above the frontmost question with no way to reach it from the admin controls.
    position: int = Field(ge=0)


class PromptPreviewIn(BaseModel):
    """A template the composer is asking about. Nothing is written for this request.

    Same 1–280 bound and same strip-then-validate rule as `PromptComposeIn`: previewing text
    the composer could not then submit would be a preview of nothing.
    """

    template_text: str = Field(min_length=1, max_length=280)

    _strip = field_validator("template_text")(_strip_required_text)


class FanoutInstanceOut(BaseModel):
    """One concrete question a fan-out would queue, and the life fact it is about."""

    model_config = ConfigDict(from_attributes=True)

    fact_id: str
    fact_name: str
    text: str


class PromptPreviewOut(BaseModel):
    """What composing this template would do, before anything lands in an elder's pile.

    `count` is what the composer renders as "This will become 4 questions", and `instances`
    is the exact list shown underneath it — a fan-out creates more than it shows, so the
    preview must say precisely how much more.

    For a template that is *not* a fan-out, `is_fanout` is false, `count` is 0, and
    `rendered_text` carries the single question that would be composed instead.
    """

    is_fanout: bool
    relation: str | None
    count: int
    instances: list[FanoutInstanceOut]
    resolved: bool
    missing: list[str]
    rendered_text: str

    @classmethod
    def from_preview(cls, preview: "FanoutPreview") -> "PromptPreviewOut":
        return cls(
            is_fanout=preview.is_fanout,
            relation=preview.relation,
            count=preview.count,
            instances=[FanoutInstanceOut.model_validate(one) for one in preview.instances],
            resolved=preview.resolved,
            missing=sorted(preview.missing),
            rendered_text=preview.rendered_text,
        )


class FanoutComposeIn(BaseModel):
    """The template to queue. Deliberately a separate model from `PromptPreviewIn` so the
    preview and the queue can diverge later without a breaking change to either."""

    template_text: str = Field(min_length=1, max_length=280)

    _strip = field_validator("template_text")(_strip_required_text)


class FanoutComposeOut(BaseModel):
    """The questions a fan-out queued, and the template row that produced them.

    `parent` is `None` when the template turned out not to be a fan-out at all — one plain
    question was composed and `prompts` holds it alone.
    """

    parent: PromptOut | None
    prompts: list[PromptOut]

    @classmethod
    def from_prompts(cls, composed: "Sequence[Prompt]") -> "FanoutComposeOut":
        """Split `compose_fanout`'s return into its parent and its children.

        The parent is identifiable by its state rather than its position in the list, so the
        fall-through case (a single `pile` prompt from `compose_custom`) needs no flag.
        """
        head, *rest = composed
        if head.state is PromptState.template:
            return cls(
                parent=PromptOut.model_validate(head),
                prompts=[PromptOut.model_validate(child) for child in rest],
            )
        return cls(parent=None, prompts=[PromptOut.model_validate(one) for one in composed])


class DrawIn(BaseModel):
    # False: "give me a question" (offer the next one, or return the current). True: "a
    # different question" — return the current one to the pile and offer a genuinely new one.
    shuffle: bool = False
