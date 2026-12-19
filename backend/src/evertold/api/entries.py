"""Entry endpoints. Thin wiring: parse and validate, call the service, serialize."""

from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from evertold.api.entry_out import entries_out, entry_out
from evertold.api.schemas import EntryCreate, EntryOut, EntryPageOut, EntryPatch, VisibilityUpdate
from evertold.auth.deps import CurrentPersonDep
from evertold.db import get_session
from evertold.journals import service
from evertold.journals.visibility import journals_written_by
from evertold.models import Visibility

router = APIRouter()

SessionDep = Annotated[Session, Depends(get_session)]


@router.post("/journals/{journal_id}/entries", status_code=201)
def create_entry(
    journal_id: str,
    payload: EntryCreate,
    current: CurrentPersonDep,
    db: SessionDep,
) -> EntryOut:
    entry = service.create_entry(
        db,
        current.person.id,
        journal_id,
        title=payload.title,
        body=payload.body,
        visibility=payload.visibility,
        occurred_precision=payload.occurred_precision,
        occurred_start=payload.occurred_start,
        occurred_end=payload.occurred_end,
        era_label=payload.era_label,
        answered_prompt_id=payload.answered_prompt_id,
    )
    return entry_out(db, current.person.id, entry)


@router.get("/journals/{journal_id}/entries")
def list_entries(
    journal_id: str,
    current: CurrentPersonDep,
    db: SessionDep,
    status: Annotated[Literal["draft", "published", "trashed"] | None, Query()] = None,
    visibility: Annotated[Visibility | None, Query()] = None,
    occurred_from: Annotated[date | None, Query()] = None,
    occurred_to: Annotated[date | None, Query()] = None,
    order: Annotated[Literal["occurred", "written"], Query()] = "occurred",
    limit: Annotated[int, Query(ge=1, le=service.MAX_PAGE_SIZE)] = service.DEFAULT_PAGE_SIZE,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> EntryPageOut:
    """One bounded page of the journal's visible entries.

    The bounds are validated here rather than in the service, so an oversized `limit` is a 422
    at the door instead of a page somebody silently did not get — the same rule
    `api/search.py::MAX_QUERY_LEN` applies to an oversized query.
    """
    page = service.list_entries(
        db,
        current.person.id,
        journal_id,
        status=status,
        visibility=visibility,
        occurred_from=occurred_from,
        occurred_to=occurred_to,
        order=order,
        limit=limit,
        offset=offset,
    )
    return EntryPageOut.from_page(
        page, entries_out(db, page.items, own=journals_written_by(db, current.person.id))
    )


@router.get("/entries/{entry_id}")
def get_entry(entry_id: str, current: CurrentPersonDep, db: SessionDep) -> EntryOut:
    return entry_out(db, current.person.id, service.get_entry(db, current.person.id, entry_id))


@router.patch("/entries/{entry_id}")
def update_entry(
    entry_id: str,
    payload: EntryPatch,
    current: CurrentPersonDep,
    db: SessionDep,
) -> EntryOut:
    # exclude_unset keeps "not sent" distinct from "set to null".
    fields = payload.model_dump(exclude_unset=True)
    entry = service.update_entry(db, current.person.id, entry_id, fields=fields)
    return entry_out(db, current.person.id, entry)


@router.post("/entries/{entry_id}/publish")
def publish_entry(entry_id: str, current: CurrentPersonDep, db: SessionDep) -> EntryOut:
    return entry_out(db, current.person.id, service.publish_entry(db, current.person.id, entry_id))


@router.put("/entries/{entry_id}/visibility")
def set_visibility(
    entry_id: str,
    payload: VisibilityUpdate,
    current: CurrentPersonDep,
    db: SessionDep,
) -> EntryOut:
    entry = service.set_visibility(
        db,
        current.person.id,
        entry_id,
        visibility=payload.visibility,
        audience_ids=payload.audience_ids,
        person_ids=payload.person_ids,
    )
    return entry_out(db, current.person.id, entry)


@router.post("/entries/{entry_id}/trash")
def trash_entry(entry_id: str, current: CurrentPersonDep, db: SessionDep) -> EntryOut:
    return entry_out(db, current.person.id, service.trash_entry(db, current.person.id, entry_id))


@router.post("/entries/{entry_id}/restore")
def restore_entry(entry_id: str, current: CurrentPersonDep, db: SessionDep) -> EntryOut:
    return entry_out(db, current.person.id, service.restore_entry(db, current.person.id, entry_id))
