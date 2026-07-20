"""Journal endpoints."""

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from evertold.api.schemas import JournalOut
from evertold.auth.deps import CurrentPersonDep
from evertold.db import get_session
from evertold.journals import service

router = APIRouter()


@router.get("/journals")
def list_journals(
    current: CurrentPersonDep,
    db: Annotated[Session, Depends(get_session)],
) -> list[JournalOut]:
    journals = service.list_journals(db, current.person.id)
    return [JournalOut.model_validate(journal) for journal in journals]
