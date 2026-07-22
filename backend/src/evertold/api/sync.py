"""Sync endpoints. Thin wiring: parse, call the sync service, serialize."""

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from evertold.api.schemas import (
    EntryOut,
    SyncOpResult,
    SyncPullIn,
    SyncPullOut,
    SyncPushIn,
    SyncPushOut,
    TombstoneOut,
)
from evertold.auth.deps import CurrentPersonDep
from evertold.db import get_session
from evertold.sync import service as sync_service

router = APIRouter(prefix="/sync")

SessionDep = Annotated[Session, Depends(get_session)]


# POST, not GET: the cursor is request state rather than an addressable resource, and a GET
# would be eligible for caching by the phase-4 service worker's API rule.
@router.post("/pull")
def pull(payload: SyncPullIn, current: CurrentPersonDep, db: SessionDep) -> SyncPullOut:
    live, gone, new_cursor, has_more = sync_service.pull(
        db, current.person.id, cursor=payload.cursor, limit=payload.limit
    )
    return SyncPullOut(
        entries=[EntryOut.model_validate(entry) for entry in live],
        tombstones=[TombstoneOut(id=entry.id, rev=entry.rev) for entry in gone],
        new_cursor=new_cursor,
        has_more=has_more,
    )


@router.post("/push")
def push(payload: SyncPushIn, current: CurrentPersonDep, db: SessionDep) -> SyncPushOut:
    outcomes = sync_service.push(db, current.person.id, current.session.id, payload.ops)
    return SyncPushOut(
        results=[
            SyncOpResult(
                op_id=op.op_id,
                status=outcome.status,  # type: ignore[arg-type]
                entry=None if outcome.entry is None else EntryOut.model_validate(outcome.entry),
                conflict_entry=(
                    None
                    if outcome.conflict_entry is None
                    else EntryOut.model_validate(outcome.conflict_entry)
                ),
                detail=outcome.detail,
            )
            for op, outcome in zip(payload.ops, outcomes, strict=True)
        ]
    )
