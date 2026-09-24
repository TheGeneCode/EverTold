"""Steward administration of a journal's own settings: audiences, default audience, cadence."""

from typing import Annotated

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.orm import Session

from evertold.api.schemas import (
    AudienceCreate,
    AudienceOut,
    AudiencePatch,
    CadenceUpdate,
    DefaultAudienceUpdate,
    JournalOut,
)
from evertold.db import get_session
from evertold.journals import service as journals_service
from evertold.people import service

router = APIRouter()

DbDep = Annotated[Session, Depends(get_session)]


def _audience_out(db: Session, audience_id: str) -> AudienceOut:
    audience = service.get_audience(db, audience_id)
    journal = service.get_journal(db, audience.journal_id)
    return AudienceOut(
        id=audience.id,
        journal_id=audience.journal_id,
        name=audience.name,
        member_ids=list(service.audience_member_ids(db, audience.id)),
        is_default=journal.default_audience_id == audience.id,
        shared_entry_count=service.audience_shared_entry_count(db, audience.id),
    )


# --- audiences ------------------------------------------------------------------------


@router.get("/journals/{journal_id}/audiences")
def list_audiences(journal_id: str, db: DbDep) -> list[AudienceOut]:
    # Deliberately unbounded: groups a Steward creates by hand, bounded by family size.
    service.get_journal(db, journal_id)
    return [_audience_out(db, audience.id) for audience in service.list_audiences(db, journal_id)]


@router.post("/journals/{journal_id}/audiences", status_code=status.HTTP_201_CREATED)
def create_audience(journal_id: str, payload: AudienceCreate, db: DbDep) -> AudienceOut:
    audience = service.create_audience(db, journal_id=journal_id, name=payload.name)
    return _audience_out(db, audience.id)


@router.patch("/audiences/{audience_id}")
def patch_audience(audience_id: str, payload: AudiencePatch, db: DbDep) -> AudienceOut:
    """Rename and/or replace membership.

    Membership goes first: `set_audience_members` can fail with `InvalidAudienceError`
    (an ungranted person), and each service call commits independently. Renaming first
    would leave the name change committed even though the request as a whole reports
    400 — QA found exactly that partial-apply with the original ordering.
    """
    if payload.member_ids is not None:
        service.set_audience_members(db, audience_id=audience_id, person_ids=payload.member_ids)
    if payload.name is not None:
        service.rename_audience(db, audience_id=audience_id, name=payload.name)
    return _audience_out(db, audience_id)


@router.delete("/audiences/{audience_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_audience(audience_id: str, db: DbDep) -> Response:
    service.delete_audience(db, audience_id=audience_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.put("/journals/{journal_id}/default-audience")
def put_default_audience(journal_id: str, payload: DefaultAudienceUpdate, db: DbDep) -> JournalOut:
    journal = service.set_default_audience(
        db, journal_id=journal_id, audience_id=payload.audience_id
    )
    return JournalOut.model_validate(journal)


# --- cadence --------------------------------------------------------------------------


@router.get("/journals/{journal_id}")
def get_journal(journal_id: str, db: DbDep) -> JournalOut:
    """One journal's settings, so the admin cadence control can render its current value.

    `GET /journals` is scoped to journals the caller *writes or is granted* — which is never
    true of a Steward, who administers everyone's journal and reads none of them. Without
    this the cadence radio group would have nothing to pre-select.
    """
    return JournalOut.model_validate(service.get_journal(db, journal_id))


@router.patch("/journals/{journal_id}/cadence")
def patch_cadence(journal_id: str, payload: CadenceUpdate, db: DbDep) -> JournalOut:
    """Set how often this journal surfaces a question.

    Steward-only, like the rest of this router — the elder never touches their own schedule.
    `CadenceUpdate` has already rejected a bad timezone or a missing count for `every_n_days`
    (422); this only persists.
    """
    journal = journals_service.set_cadence(
        db,
        journal_id=journal_id,
        cadence=payload.cadence,
        cadence_n=payload.cadence_n,
        timezone=payload.timezone,
    )
    return JournalOut.model_validate(journal)
