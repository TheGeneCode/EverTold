"""Reactions on entries: leaving one, taking one back, and reading what a memory collected.

Grant-guarded, not journaler-guarded — like `viewer.py` and for the same reason: reacting is
what a grant is for. The service composes `visible_entry_filter` and refuses an unreachable
entry with `NotFoundError`, so nothing about which entries exist can be learned from a
response here. Keep it that way: do not add a branch that distinguishes "no such entry" from
"not yours".

No `try`/`except` here: like every other router in this package, HTTP status mapping happens
once, centrally, via the `_ERROR_MAP` exception handlers registered in `main.py`.
"""

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from evertold.api.schemas import ReactionIn, ReactionOut
from evertold.auth.deps import CurrentPersonDep
from evertold.db import get_session
from evertold.reactions import service

router = APIRouter()

DbDep = Annotated[Session, Depends(get_session)]


@router.post("/entries/{entry_id}/reactions")
def set_reaction(
    entry_id: str, payload: ReactionIn, current: CurrentPersonDep, db: DbDep
) -> ReactionOut | None:
    """Leave this emoji on the memory, or take it back when `on` is false.

    Returns null for a clear that had nothing to clear — the caller's intent is already true,
    which is not an error.
    """
    if payload.on:
        reaction = service.set_reaction(db, current.person.id, entry_id, payload.emoji)
    else:
        reaction = service.clear_reaction(db, current.person.id, entry_id, payload.emoji)
        if reaction is None:
            return None
    return ReactionOut.model_validate(reaction)


@router.get("/entries/{entry_id}/reactions")
def list_reactions(entry_id: str, current: CurrentPersonDep, db: DbDep) -> list[ReactionOut]:
    """Every live reaction on one memory, oldest first, for anyone who may read that memory."""
    rows = service.list_for_entry(db, current.person.id, entry_id)
    return [ReactionOut.model_validate(row) for row in rows]
