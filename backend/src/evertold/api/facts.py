"""Life-fact endpoints: the Journaler's own facts, and a Viewer's suggestion.

Journaler routes go through `_require_journaler` (via the service), the same 404-vs-403
oracle every entry and prompt write uses. The one Viewer route — `POST …/facts/suggest` —
is the only place in this feature a non-journaler writes, so it guards on a grant instead
(`_require_reader`) and lands a `suggested` row that cannot personalize a prompt until the
Journaler or Steward confirms it.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from evertold.api.schemas import LifeFactCreate, LifeFactOut, LifeFactPatch, LifeFactSuggestIn
from evertold.auth.deps import CurrentPersonDep
from evertold.db import get_session
from evertold.facts import service as facts_service
from evertold.journals.service import _require_journaler

router = APIRouter()

DbDep = Annotated[Session, Depends(get_session)]


@router.get("/journals/{journal_id}/facts")
def list_facts(journal_id: str, current: CurrentPersonDep, db: DbDep) -> list[LifeFactOut]:
    """Every live fact in a journal, suggestions included so the Journaler can act on them."""
    _require_journaler(db, current.person.id, journal_id)
    facts = facts_service.list_facts(db, journal_id, include_suggested=True)
    return [LifeFactOut.model_validate(fact) for fact in facts]


@router.post("/journals/{journal_id}/facts", status_code=status.HTTP_201_CREATED)
def create_fact(
    journal_id: str, payload: LifeFactCreate, current: CurrentPersonDep, db: DbDep
) -> LifeFactOut:
    """Record (or correct, for a singleton role) one of the Journaler's own facts."""
    fact = facts_service.upsert_fact(
        db,
        current.person.id,
        journal_id,
        kind=payload.kind,
        name=payload.name,
        role=payload.role,
        relation=payload.relation,
        birth_year=payload.birth_year,
        death_year=payload.death_year,
        start_year=payload.start_year,
        end_year=payload.end_year,
        details=payload.details,
    )
    return LifeFactOut.model_validate(fact)


@router.patch("/facts/{fact_id}")
def patch_fact(
    fact_id: str, payload: LifeFactPatch, current: CurrentPersonDep, db: DbDep
) -> LifeFactOut:
    """Edit a fact. Only the fields actually sent are applied (set-only)."""
    journal = facts_service.journal_for_fact(db, fact_id)
    fact = facts_service.update_fact(
        db,
        current.person.id,
        journal.id,
        fact_id,
        fields=payload.model_dump(exclude_unset=True),
    )
    return LifeFactOut.model_validate(fact)


@router.post("/facts/{fact_id}/trash")
def trash_fact(fact_id: str, current: CurrentPersonDep, db: DbDep) -> LifeFactOut:
    """Soft-delete a fact into the 30-day trash. Idempotent, never destructive."""
    journal = facts_service.journal_for_fact(db, fact_id)
    fact = facts_service.trash_fact(db, current.person.id, journal.id, fact_id)
    return LifeFactOut.model_validate(fact)


@router.post("/facts/{fact_id}/restore")
def restore_fact(fact_id: str, current: CurrentPersonDep, db: DbDep) -> LifeFactOut:
    """Restore a fact from the trash. Idempotent."""
    journal = facts_service.journal_for_fact(db, fact_id)
    fact = facts_service.restore_fact(db, current.person.id, journal.id, fact_id)
    return LifeFactOut.model_validate(fact)


@router.post("/facts/{fact_id}/confirm")
def confirm_fact(fact_id: str, current: CurrentPersonDep, db: DbDep) -> LifeFactOut:
    """Turn a suggestion into a fact. Journaler-only; idempotent."""
    journal = facts_service.journal_for_fact(db, fact_id)
    fact = facts_service.confirm_fact(db, current.person.id, journal.id, fact_id)
    return LifeFactOut.model_validate(fact)


@router.post("/journals/{journal_id}/facts/suggest", status_code=status.HTTP_201_CREATED)
def suggest_fact(
    journal_id: str, payload: LifeFactSuggestIn, current: CurrentPersonDep, db: DbDep
) -> LifeFactOut:
    """A Viewer proposes a fact. Needs a grant on this journal, not journaler rights."""
    fact = facts_service.suggest_fact(
        db,
        current.person.id,
        journal_id,
        kind=payload.kind,
        name=payload.name,
        relation=payload.relation,
        role=payload.role,
        birth_year=payload.birth_year,
    )
    return LifeFactOut.model_validate(fact)
