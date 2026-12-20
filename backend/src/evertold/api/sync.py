"""Sync endpoints. Thin wiring: parse, call the sync service, serialize."""

import logging
from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from evertold.api.entry_out import entries_out
from evertold.api.schemas import (
    LifeFactOut,
    PromptOut,
    ReactionOut,
    SyncOpResult,
    SyncPullIn,
    SyncPullOut,
    SyncPushIn,
    SyncPushOut,
    TombstoneOut,
)
from evertold.auth.deps import CurrentPersonDep
from evertold.auth.ratelimit import RateLimit, limiter, session_bucket
from evertold.config import get_settings
from evertold.db import get_session
from evertold.journals.visibility import journals_written_by
from evertold.sync import pull as sync_pull
from evertold.sync import push as sync_push

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/sync")

SessionDep = Annotated[Session, Depends(get_session)]

_TOO_MANY_ATTEMPTS = "Too many attempts. Please wait a moment and try again."


def _enforce_sync_rate_limit(request: Request, current: CurrentPersonDep) -> None:
    limit = RateLimit(
        max_attempts=get_settings().sync_attempts_per_minute, window=timedelta(minutes=1)
    )
    bucket = session_bucket(request, "sync", session_id=current.session.id)
    if not limiter.check(bucket, limit):
        logger.warning("Rate-limited a sync call")
        raise HTTPException(status_code=429, detail=_TOO_MANY_ATTEMPTS)


# POST, not GET: the cursor is request state rather than an addressable resource, and a GET
# would be eligible for caching by the phase-4 service worker's API rule.
@router.post("/pull")
def pull(
    payload: SyncPullIn, request: Request, current: CurrentPersonDep, db: SessionDep
) -> SyncPullOut:
    _enforce_sync_rate_limit(request, current)
    page = sync_pull.pull(
        db,
        current.person.id,
        cursor=payload.cursor,
        limit=payload.limit,
        resync_ok=payload.resync_ok,
        resync_seen=payload.resync_seen,
    )
    own = journals_written_by(db, current.person.id)
    return SyncPullOut(
        entries=entries_out(db, page.entries, own=own),
        prompts=[PromptOut.for_reader(p, sees_facts=p.journal_id in own) for p in page.prompts],
        facts=[LifeFactOut.model_validate(fact) for fact in page.facts],
        reactions=[ReactionOut.model_validate(r) for r in page.reactions],
        entry_tombstones=[TombstoneOut(id=row.id, rev=row.rev) for row in page.entry_tombstones],
        prompt_tombstones=[TombstoneOut(id=row.id, rev=row.rev) for row in page.prompt_tombstones],
        fact_tombstones=[TombstoneOut(id=row.id, rev=row.rev) for row in page.fact_tombstones],
        reaction_tombstones=[
            TombstoneOut(id=row.id, rev=row.rev) for row in page.reaction_tombstones
        ],
        new_cursor=page.new_cursor,
        has_more=page.has_more,
        journal_ids=page.journal_ids,
        resync=page.resync,
        resync_rev=page.resync_rev,
    )


@router.post("/push")
def push(
    payload: SyncPushIn, request: Request, current: CurrentPersonDep, db: SessionDep
) -> SyncPushOut:
    _enforce_sync_rate_limit(request, current)
    outcomes = sync_push.push(db, current.person.id, current.session.id, payload.ops)
    own = journals_written_by(db, current.person.id)
    pushed = [row for outcome in outcomes for row in (outcome.entry, outcome.conflict_entry) if row]
    entry_payloads = {out.id: out for out in entries_out(db, pushed, own=own)}
    return SyncPushOut(
        results=[
            SyncOpResult(
                op_id=op.op_id,
                status=outcome.status,  # type: ignore[arg-type]
                entry=None if outcome.entry is None else entry_payloads[outcome.entry.id],
                prompt=(
                    None
                    if outcome.prompt is None
                    else PromptOut.for_reader(
                        outcome.prompt, sees_facts=outcome.prompt.journal_id in own
                    )
                ),
                fact=None if outcome.fact is None else LifeFactOut.model_validate(outcome.fact),
                reaction=(
                    None
                    if outcome.reaction is None
                    else ReactionOut.model_validate(outcome.reaction)
                ),
                conflict_entry=(
                    None
                    if outcome.conflict_entry is None
                    else entry_payloads[outcome.conflict_entry.id]
                ),
                detail=outcome.detail,
            )
            for op, outcome in zip(payload.ops, outcomes, strict=True)
        ]
    )
