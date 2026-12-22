"""Journaler-facing prompt endpoints: today's question, pulling one on demand, and fan-out.

Read-and-draw only for the state machine. Every state transition (answer / skip / snooze / …)
syncs through the offline outbox in phase 4, so it deliberately lives in the sync push path,
not here. What an elder needs online is exactly two things: to see today's question, and to
ask for one.

The two fan-out routes are the deliberate exception, and they are online-only by design (see
`plans/life-facts-personalization/strategy-life-facts-personalization.md`): a fan-out expands
against the journal's *current* life facts and writes N rows in one transaction, neither of
which a client mirror can decide for itself. Do not "fix" this by adding an outbox verb — a
queued-offline fan-out would replay against a different collection than the one previewed.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from evertold.api.prompt_out import prompt_out
from evertold.api.schemas import (
    DrawIn,
    FanoutComposeIn,
    FanoutComposeOut,
    PromptOut,
    PromptPreviewIn,
    PromptPreviewOut,
)
from evertold.auth.deps import CurrentPersonDep
from evertold.db import get_session
from evertold.journals.service import NotFoundError
from evertold.prompts import service

router = APIRouter()

DbDep = Annotated[Session, Depends(get_session)]


@router.get("/journals/{journal_id}/prompts/today")
def todays_prompt(journal_id: str, current: CurrentPersonDep, db: DbDep) -> PromptOut | None:
    """Today's question, or `null` when nothing is currently offered.

    `current_offered` is a system read with no guard of its own, so the journaler check is
    applied here: a stranger must not be able to tell a real journal id from a fake one, and
    404-vs-null would be exactly that oracle. A non-journaler therefore gets 404, not `null`.
    """
    service._require_journaler(db, current.person.id, journal_id)
    prompt = service.current_offered(db, journal_id)
    return prompt_out(db, prompt, own=frozenset({journal_id})) if prompt is not None else None


@router.post("/journals/{journal_id}/prompts/draw")
def draw_prompt(
    journal_id: str, payload: DrawIn, current: CurrentPersonDep, db: DbDep
) -> PromptOut:
    """Pull a question on demand — "give me a question" or "a different question".

    The journaler guard goes first and covers both branches (`offer_next` is an unguarded
    system function). With `shuffle`, return the current question to the pile and offer a
    genuinely different one. Without it, offer the next pile/reservoir question, or hand back
    the current one if there already is one. When there is nothing left to offer — an empty
    reservoir, or the shuffled-away question was the only drawable one — that is a
    plain-language 404, not an error the elder must decode.
    """
    person_id = current.person.id
    service._require_journaler(db, person_id, journal_id)
    if payload.shuffle:
        prompt = service.shuffle_current(db, person_id, journal_id)
    else:
        prompt = service.ensure_offered(db, journal_id)
    if prompt is None:
        raise NotFoundError("There are no more questions right now.")
    return prompt_out(db, prompt, own=frozenset({journal_id}))


@router.post("/journals/{journal_id}/prompts/preview")
def preview_prompt(
    journal_id: str, payload: PromptPreviewIn, current: CurrentPersonDep, db: DbDep
) -> PromptPreviewOut:
    """What this template would queue — how many questions, and exactly which ones.

    Writes nothing, takes no lock, and is safe to call on every keystroke behind a debounce.
    The journaler guard runs first for the same reason `todays_prompt`'s does: a stranger must
    not learn a real journal id from the difference between a 404 and a preview.

    **Online-only by design** — see this module's docstring and the strategy doc. There is no
    offline verb for this and there must not be one.
    """
    service._require_journaler(db, current.person.id, journal_id)
    preview = service.preview_fanout(db, journal_id, template_text=payload.template_text)
    return PromptPreviewOut.from_preview(preview)


@router.post("/journals/{journal_id}/prompts/fanout", status_code=status.HTTP_201_CREATED)
def compose_fanout_prompts(
    journal_id: str, payload: FanoutComposeIn, current: CurrentPersonDep, db: DbDep
) -> FanoutComposeOut:
    """Queue the questions the preview just described — one per collection member.

    All of them land in one transaction, or none do. A template that turns out not to be a
    fan-out composes a single ordinary question instead, with `parent` null: the composer
    calls this one endpoint regardless of what was typed.

    **Online-only by design** — see this module's docstring and the strategy doc. A fan-out
    expands against the collection as it stands *now*, which is precisely why it cannot be
    replayed later from an outbox.
    """
    composed = service.compose_fanout(
        db,
        current.person.id,
        journal_id,
        template_text=payload.template_text,
        author_person_id=current.person.id,
    )
    return FanoutComposeOut.from_prompts(composed)
