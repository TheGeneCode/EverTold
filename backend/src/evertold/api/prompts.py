"""Journaler-facing prompt endpoints: today's question, and pulling one on demand.

Read-and-draw only. Every state transition (answer / skip / snooze / …) syncs through the
offline outbox in phase 4, so it deliberately lives in the sync push path, not here. What an
elder needs online is exactly two things: to see today's question, and to ask for one.
"""

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from evertold.api.schemas import DrawIn, PromptOut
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
    return PromptOut.model_validate(prompt) if prompt is not None else None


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
    return PromptOut.model_validate(prompt)
