"""Steward control panel over a journal's life facts and its suggestion inbox."""

from typing import Annotated

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from evertold.api.schemas import LifeFactCreate, LifeFactOut, LifeFactPatch
from evertold.db import get_session
from evertold.facts import service as facts_service
from evertold.models import Journal
from evertold.people import service

router = APIRouter()

DbDep = Annotated[Session, Depends(get_session)]


# --- life facts -----------------------------------------------------------------------
#
# The Steward's panel over a journal's life facts and its suggestion inbox. As with prompts,
# every write passes the journal's own `journaler_person_id` as the service's `person_id` —
# satisfying the same `_require_journaler` guard rather than a Steward bypass in the domain
# service. A Steward-created fact carries `suggested_by_person_id=None`: the Steward is
# recording it directly, not proposing it as a family member would.


def _fact_journal(db: Session, fact_id: str) -> Journal:
    """The journal a fact belongs to, for the per-fact admin routes below."""
    return facts_service.journal_for_fact(db, fact_id)


@router.get("/journals/{journal_id}/facts")
def list_journal_facts(journal_id: str, db: DbDep) -> list[LifeFactOut]:
    """Every live fact in a journal, suggestions included, for the Steward's panel + inbox."""
    # Deliberately unbounded: a journal's cast of named people, bounded by family size.
    service.get_journal(db, journal_id)
    facts = facts_service.list_facts(db, journal_id, include_suggested=True)
    return [LifeFactOut.model_validate(fact) for fact in facts]


@router.post("/journals/{journal_id}/facts", status_code=status.HTTP_201_CREATED)
def create_journal_fact(journal_id: str, payload: LifeFactCreate, db: DbDep) -> LifeFactOut:
    """Record a fact into a journal on the Steward's behalf (a singleton role upserts)."""
    journal = service.get_journal(db, journal_id)
    fact = facts_service.upsert_fact(
        db,
        journal.journaler_person_id,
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
        suggested_by_person_id=None,
    )
    return LifeFactOut.model_validate(fact)


@router.patch("/facts/{fact_id}")
def patch_journal_fact(fact_id: str, payload: LifeFactPatch, db: DbDep) -> LifeFactOut:
    """Edit a fact on the Steward's behalf. Set-only, like the journaler route."""
    journal = _fact_journal(db, fact_id)
    fact = facts_service.update_fact(
        db,
        journal.journaler_person_id,
        journal.id,
        fact_id,
        fields=payload.model_dump(exclude_unset=True),
    )
    return LifeFactOut.model_validate(fact)


@router.post("/facts/{fact_id}/confirm")
def confirm_journal_fact(fact_id: str, db: DbDep) -> LifeFactOut:
    """Confirm a suggested fact, turning it into one that can personalize prompts. Idempotent."""
    journal = _fact_journal(db, fact_id)
    fact = facts_service.confirm_fact(db, journal.journaler_person_id, journal.id, fact_id)
    return LifeFactOut.model_validate(fact)


@router.post("/facts/{fact_id}/trash")
def trash_journal_fact(fact_id: str, db: DbDep) -> LifeFactOut:
    """Retire a fact to the 30-day trash. Soft delete, idempotent, never destructive."""
    journal = _fact_journal(db, fact_id)
    fact = facts_service.trash_fact(db, journal.journaler_person_id, journal.id, fact_id)
    return LifeFactOut.model_validate(fact)
