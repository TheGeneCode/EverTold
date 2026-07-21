"""Journal endpoints."""

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from evertold.api.schemas import JournalAudienceOut, JournalOut, JournalReaderOut
from evertold.auth.deps import CurrentPersonDep
from evertold.db import get_session
from evertold.journals import service

router = APIRouter()

DbDep = Annotated[Session, Depends(get_session)]


@router.get("/journals")
def list_journals(
    current: CurrentPersonDep,
    db: DbDep,
) -> list[JournalOut]:
    journals = service.list_journals(db, current.person.id)
    return [JournalOut.model_validate(journal) for journal in journals]


@router.get("/journals/{journal_id}/audiences")
def list_journal_audiences(
    journal_id: str,
    current: CurrentPersonDep,
    db: DbDep,
) -> list[JournalAudienceOut]:
    """The groups the Journaler can point a single entry at.

    Read-only and journaler-scoped. The Steward's `/admin` equivalent stays the only way to
    *change* a group; this route exists purely so the elder's visibility picker has names
    to show.
    """
    audiences = service.list_journal_audiences(db, current.person.id, journal_id)
    return [JournalAudienceOut.model_validate(audience) for audience in audiences]


@router.get("/journals/{journal_id}/readers")
def list_journal_readers(
    journal_id: str,
    current: CurrentPersonDep,
    db: DbDep,
) -> list[JournalReaderOut]:
    """The individual people the Journaler can point a single entry at."""
    readers = service.list_journal_readers(db, current.person.id, journal_id)
    return [JournalReaderOut.model_validate(reader) for reader in readers]
