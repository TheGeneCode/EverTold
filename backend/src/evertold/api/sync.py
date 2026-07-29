"""Sync endpoints. Thin wiring: parse, call the sync service, serialize."""

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from evertold.api.schemas import (
    EntryOut,
    LifeFactOut,
    PromptOut,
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
    page = sync_service.pull(db, current.person.id, cursor=payload.cursor, limit=payload.limit)
    return SyncPullOut(
        entries=[EntryOut.model_validate(entry) for entry in page.entries],
        prompts=[PromptOut.model_validate(prompt) for prompt in page.prompts],
        facts=[LifeFactOut.model_validate(fact) for fact in page.facts],
        entry_tombstones=[TombstoneOut(id=row.id, rev=row.rev) for row in page.entry_tombstones],
        prompt_tombstones=[TombstoneOut(id=row.id, rev=row.rev) for row in page.prompt_tombstones],
        fact_tombstones=[TombstoneOut(id=row.id, rev=row.rev) for row in page.fact_tombstones],
        new_cursor=page.new_cursor,
        has_more=page.has_more,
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
                prompt=(
                    None if outcome.prompt is None else PromptOut.model_validate(outcome.prompt)
                ),
                fact=None if outcome.fact is None else LifeFactOut.model_validate(outcome.fact),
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
