"""Viewer-facing endpoints: asking questions, and seeing what became of them.

Deliberately a separate router from `prompts.py`, which is Journaler-only by its own docstring
("Journaler-facing prompt endpoints"). Mixing a grant-guarded route into a module whose every
other route is `_require_journaler`-guarded is how a guard eventually gets copied from the
wrong neighbour.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from evertold.api.schemas import AskOut, PromptOut, ViewerAskIn
from evertold.auth.deps import CurrentPersonDep
from evertold.db import get_session
from evertold.prompts import service

router = APIRouter()

DbDep = Annotated[Session, Depends(get_session)]


@router.post("/journals/{journal_id}/asks", status_code=status.HTTP_201_CREATED)
def ask_question(
    journal_id: str, payload: ViewerAskIn, current: CurrentPersonDep, db: DbDep
) -> PromptOut:
    """Ask the Journaler something — free-standing, or about one entry.

    Grant-guarded, not journaler-guarded: asking is what a grant is for. The service derives
    `source` from `about_entry_id` and refuses an entry the asker cannot see, so nothing about
    which entries exist can be learned from the response.
    """
    prompt = service.compose_question(
        db,
        current.person.id,
        journal_id,
        text=payload.text,
        about_entry_id=payload.about_entry_id,
    )
    return PromptOut.model_validate(prompt)


@router.get("/asks")
def list_asks(current: CurrentPersonDep, db: DbDep) -> list[AskOut]:
    """Questions the caller asked, newest first, with the answer only when they may read it."""
    return [AskOut.from_ask(ask) for ask in service.list_asks(db, current.person.id)]
