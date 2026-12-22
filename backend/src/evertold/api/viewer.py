"""Viewer-facing endpoints: asking questions, and seeing what became of them.

Deliberately a separate router from `prompts.py`, which is Journaler-only by its own docstring
("Journaler-facing prompt endpoints"). Mixing a grant-guarded route into a module whose every
other route is `_require_journaler`-guarded is how a guard eventually gets copied from the
wrong neighbour.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from evertold.api.prompt_out import prompt_out
from evertold.api.schemas import (
    AskPageOut,
    NotificationPageOut,
    PromptOut,
    ViewerAskIn,
)
from evertold.auth.deps import CurrentPersonDep
from evertold.db import get_session
from evertold.journals.visibility import journals_written_by
from evertold.notifications import service as notifications
from evertold.paging import DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE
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
        visibility=payload.visibility,
        telling_group_id=(
            None if payload.telling_group_id is None else str(payload.telling_group_id)
        ),
    )
    return prompt_out(db, prompt, own=journals_written_by(db, current.person.id))


@router.get("/asks")
def list_asks(
    current: CurrentPersonDep,
    db: DbDep,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> AskPageOut:
    """One bounded page of the caller's own questions, newest first, answer if they may read it."""
    page = service.list_asks(db, current.person.id, limit=limit, offset=offset)
    return AskPageOut.from_page(page)


@router.get("/notifications")
def list_notifications(
    current: CurrentPersonDep,
    db: DbDep,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> NotificationPageOut:
    """One bounded page of what the bell shows. Only notifications whose entry the caller may
    still read."""
    page = notifications.list_for(db, current.person.id, limit=limit, offset=offset)
    return NotificationPageOut.from_page(page)


@router.post("/notifications/{notification_id}/read", status_code=status.HTTP_204_NO_CONTENT)
def read_notification(notification_id: str, current: CurrentPersonDep, db: DbDep) -> None:
    """Mark one read. Always 204: an unknown id and somebody else's id are the same non-answer."""
    notifications.mark_read(db, current.person.id, notification_id)


@router.post("/notifications/read-all")
def read_all_notifications(current: CurrentPersonDep, db: DbDep) -> dict[str, int]:
    """Clear the bell. Returns how many were actually marked."""
    return {"marked": notifications.mark_all_read(db, current.person.id)}
