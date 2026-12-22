"""Steward control panel over a journal's question pile."""

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from evertold import paging
from evertold.api.schemas import (
    FanoutComposeIn,
    FanoutComposeOut,
    PromptComposeIn,
    PromptOut,
    PromptPageOut,
    PromptPreviewIn,
    PromptPreviewOut,
    PromptReorderIn,
    SharedQuestionIn,
    SharedQuestionOut,
)
from evertold.auth.deps import StewardDep
from evertold.db import get_session
from evertold.models import Journal
from evertold.people import service
from evertold.prompts import service as prompts_service

logger = logging.getLogger(__name__)

router = APIRouter()

DbDep = Annotated[Session, Depends(get_session)]


# --- prompts --------------------------------------------------------------------------
#
# The Steward's control panel over a journal's question pile. It exists because the elder
# never manages anything: curating what gets asked is the Steward's job, and they write into
# *someone else's* journal, which the journaler-only sync push path forbids on purpose.
#
# Every write below therefore passes the journal's own `journaler_person_id` as the service's
# `person_id` — satisfying the same `_require_journaler` guard a Journaler's own write goes
# through, rather than adding a Steward bypass inside the domain service — while
# `author_person_id` records who actually wrote the question.


def _prompt_journal(db: Session, prompt_id: str) -> Journal:
    """The journal a prompt belongs to, for the per-prompt routes below."""
    return prompts_service.journal_for_prompt(db, prompt_id)


@router.get("/journals/{journal_id}/prompts")
def list_journal_prompts(
    journal_id: str,
    db: DbDep,
    limit: Annotated[int, Query(ge=1, le=paging.MAX_PAGE_SIZE)] = paging.DEFAULT_PAGE_SIZE,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> PromptPageOut:
    """The full pile in every state — offered, answered, skipped and snoozed included.

    Deliberately not `list_pile`: that one answers "what is this elder still waiting to be
    asked", which is the Journaler's question, not the Steward's. One bounded page; see
    `prompts/service.py::list_all_prompts` for why this list needs paging at all.
    """
    service.get_journal(db, journal_id)
    page = prompts_service.list_all_prompts(db, journal_id, limit=limit, offset=offset)
    return PromptPageOut.from_page(page)


@router.post("/journals/{journal_id}/prompts", status_code=status.HTTP_201_CREATED)
def compose_journal_prompt(
    journal_id: str, payload: PromptComposeIn, current: StewardDep, db: DbDep
) -> PromptOut:
    """Add a custom question to a journal's pile on the Steward's behalf."""
    journal = service.get_journal(db, journal_id)
    prompt = prompts_service.compose_custom(
        db,
        journal.journaler_person_id,
        journal_id,
        text=payload.text,
        author_person_id=current.person.id,
    )
    logger.info(
        "Steward %s composed prompt %s in journal %s", current.person.id, prompt.id, journal_id
    )
    return PromptOut.model_validate(prompt)


@router.post("/shared-questions", status_code=status.HTTP_201_CREATED)
def compose_shared_question(
    payload: SharedQuestionIn, current: StewardDep, db: DbDep
) -> SharedQuestionOut:
    """One question into several journals at once, linked as a shared question.

    Not under `/prompts/...` so it can never collide with a per-prompt route. A retired or
    unknown journal is the same 404, and nothing is written unless every journal resolves.
    """
    journals: list[Journal] = []
    for journal_id in payload.journal_ids:
        journal = service.get_journal(db, journal_id)
        if journal.retired_at is not None:
            raise service.PersonNotFoundError("We couldn't find that journal.")
        journals.append(journal)
    prompts = prompts_service.compose_shared(
        db, journals, text=payload.text, author_person_id=current.person.id
    )
    logger.info(
        "Steward %s composed a shared question into %d journals", current.person.id, len(prompts)
    )
    return SharedQuestionOut(prompts=[PromptOut.model_validate(p) for p in prompts])


@router.post("/journals/{journal_id}/prompts/preview")
def preview_journal_prompt(
    journal_id: str, payload: PromptPreviewIn, db: DbDep
) -> PromptPreviewOut:
    """What this template would queue into the elder's pile — count and exact questions.

    Read-only: nothing is written, so the Steward can watch the preview update as they type.
    Online-only by design, like its Journaler twin (see `api/prompts.py`'s module docstring).
    """
    service.get_journal(db, journal_id)
    preview = prompts_service.preview_fanout(db, journal_id, template_text=payload.template_text)
    return PromptPreviewOut.from_preview(preview)


@router.post("/journals/{journal_id}/prompts/fanout", status_code=status.HTTP_201_CREATED)
def compose_journal_fanout(
    journal_id: str, payload: FanoutComposeIn, current: StewardDep, db: DbDep
) -> FanoutComposeOut:
    """Queue one question per collection member into a journal, on the Steward's behalf.

    Writes as the journaler and records the real author, the same rule the composing route
    above documents. All the questions land in one transaction, or none of them do.
    """
    journal = service.get_journal(db, journal_id)
    composed = prompts_service.compose_fanout(
        db,
        journal.journaler_person_id,
        journal_id,
        template_text=payload.template_text,
        author_person_id=current.person.id,
    )
    logger.info(
        "Steward %s composed %d fan-out question(s) in journal %s",
        current.person.id,
        len(composed),
        journal_id,
    )
    return FanoutComposeOut.from_prompts(composed)


@router.patch("/prompts/{prompt_id}")
def reorder_journal_prompt(prompt_id: str, payload: PromptReorderIn, db: DbDep) -> PromptOut:
    """Move a custom question within the pile. Reservoir questions cannot be reordered (409)."""
    journal = _prompt_journal(db, prompt_id)
    prompt = prompts_service.reorder_custom(
        db, journal.journaler_person_id, journal.id, prompt_id, position=payload.position
    )
    return PromptOut.model_validate(prompt)


@router.post("/prompts/{prompt_id}/retire")
def retire_journal_prompt(prompt_id: str, db: DbDep) -> PromptOut:
    """Retire a question to the 30-day trash. Soft delete, idempotent, never destructive."""
    journal = _prompt_journal(db, prompt_id)
    prompt = prompts_service.retire_prompt(db, journal.journaler_person_id, journal.id, prompt_id)
    return PromptOut.model_validate(prompt)
