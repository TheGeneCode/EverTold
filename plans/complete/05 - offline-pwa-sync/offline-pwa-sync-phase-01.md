# Plan: Offline PWA & Sync — Phase 1: Server sync endpoints

## Phase Context

Phase 1 of 5. Prior phases established the entry service layer
([journals/service.py](backend/src/evertold/journals/service.py)), the single visibility
predicate ([visibility.py](backend/src/evertold/journals/visibility.py)), and the rev-stamping
`before_flush` listener ([sync/revision.py](backend/src/evertold/sync/revision.py)) — plus the
`rev_counter`, `sync_op`, and `entry.conflict_of_entry_id` schema, all already migrated.

This phase adds `POST /api/sync/pull` and `POST /api/sync/push`: a cursor-paged, visibility-
filtered pull with tombstones, and a replay-safe push that applies ops through the existing
service functions and turns `base_rev` mismatches into private conflict copies.

Run this first. **No Alembic migration is needed** — verify with `test_migrations.py`, which
already guards model↔migration drift.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

See `strategy-offline-pwa-sync.md` for stack decisions and the architecture tree.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Rev sequence + write stamping | `from evertold.sync.revision import next_rev` (listener is already registered on the session factory in `db.py` — the push path inherits stamping) |
| Visibility predicate | `from evertold.journals.visibility import visible_entry_filter` |
| Entry writes | `from evertold.journals import service` — `create_entry`, `update_entry`, `publish_entry`, `set_visibility`, `trash_entry`, `restore_entry` |
| Domain exceptions | `from evertold.journals.service import ConflictStateError, ForbiddenError, InvalidShareTargetError, NotFoundError` |
| Auth + device session | `from evertold.auth.deps import CurrentPersonDep` → `current.person.id`, `current.session.id` |
| Models | `from evertold.models import Entry, Grant, Journal, SyncOp, Visibility` |
| Existing response schema | `EntryOut` in [api/schemas.py](backend/src/evertold/api/schemas.py) — reused verbatim for pulled rows and op results |
| Test fixtures | [tests/conftest.py](backend/tests/conftest.py) `client`, `app_db`; [tests/factories.py](backend/tests/factories.py) `make_entry` |
| Analogous router | [api/entries.py](backend/src/evertold/api/entries.py) — thin parse → service → serialize |

## Approach

Pull runs **one** `rev`-ordered query over `entry` scoped to journals the caller can reach,
then partitions each row in Python into `entries` (passes `visible_entry_filter` and not
tombstoned) vs `tombstones` (everything else). Two independently-paged lists could skew the
cursor and silently skip rows; one query with one `LIMIT` cannot. A tombstone therefore means
"drop this id from your mirror" — deleted *or* no longer visible — which is exactly what a
disposable mirror needs and leaks only an id inside a journal the caller already reads.

Push processes ops sequentially, each in its own transaction, so one bad op cannot roll back
its neighbours. Idempotency is a `SyncOp` row keyed on the client's `op_id`. Every op
dispatches to an existing `journals.service` function, so journaler-only writes, trash rules,
and share validation are inherited rather than re-stated. `base_rev` is checked **only for
`entry.update`** (per ARCHITECTURE: "base_rev mismatch on an entry-body update");
publish/trash/restore/visibility are idempotent state-sets where a stale rev is meaningless.

Rejected alternatives: applying ops directly against the ORM (would fork the visibility and
journaler rules), and a whole-batch transaction (one permanently-invalid op would block every
later op forever).

## Implementation Steps

### Step 1 — Sync request/response schemas
**Model:** opus — the wire contract every later phase codes against; a wrong shape here costs four phases.

Append to `backend/src/evertold/api/schemas.py` (after `EntryOut`, which these reference):

```python
class TombstoneOut(BaseModel):
    """A row the client must drop from its mirror.

    Deliberately covers two cases with one shape: the row was tombstoned (`deleted_at`
    set), or it is simply no longer visible to this caller. A disposable mirror needs the
    same action in both cases — forget it — and carrying only the id means an invisible
    row never leaks its content on the way out.
    """

    id: str
    rev: int


class SyncPullIn(BaseModel):
    # 0 means "I have nothing; send me everything" — the full re-mirror the disposable-
    # mirror design (RESEARCH §2) relies on being cheap.
    cursor: int = Field(default=0, ge=0)
    limit: int = Field(default=200, ge=1, le=1000)


class SyncPullOut(BaseModel):
    entries: list[EntryOut]
    tombstones: list[TombstoneOut]
    # The highest rev the client may now claim to hold. Never advanced past a row that
    # was cut by the limit, or the skipped rows would be invisible forever.
    new_cursor: int
    has_more: bool


SyncAction = Literal["create", "update", "publish", "trash", "restore", "set_visibility"]


class SyncOpIn(BaseModel):
    """One client intent. `op_id` is the idempotency key and is never server-generated."""

    op_id: str = Field(min_length=1, max_length=36)
    entity: Literal["entry"]
    action: SyncAction
    # Client-minted UUIDv7 (see models/base.py:new_id). Required for every action including
    # `create`, so an offline row has a stable identity from the first keystroke.
    entity_id: str = Field(min_length=1, max_length=36)
    payload: dict[str, Any] = Field(default_factory=dict)
    # Only meaningful for `update`. None means "I did not track a base" and skips the
    # conflict check entirely.
    base_rev: int | None = None


class SyncPushIn(BaseModel):
    # Bounded so one push cannot pin the single SQLite writer for an unbounded time.
    ops: list[SyncOpIn] = Field(default_factory=list, max_length=200)


class SyncOpResult(BaseModel):
    """What happened to one op.

    `rejected` is a deliberate addition to ARCHITECTURE's `applied | duplicate | conflict`.
    Without it, an op that can never succeed (the entry is in the trash, the journal is not
    the caller's) would sit at the head of the outbox and retry forever, blocking every
    write queued behind it. The client drops a `rejected` op and surfaces nothing — the
    entry is already correct on the server.
    """

    op_id: str
    status: Literal["applied", "duplicate", "conflict", "rejected"]
    # The authoritative server row after the op. Present for every status except a
    # `rejected` op whose target does not exist.
    entry: EntryOut | None = None
    # Only on `conflict`: the private draft copy holding the losing text.
    conflict_entry: EntryOut | None = None
    # Only on `rejected`: plain-language copy, logged client-side, never shown as a dialog.
    detail: str | None = None


class SyncPushOut(BaseModel):
    results: list[SyncOpResult]
```

Add `Any` to the `typing` import line (`from typing import Any, Literal, Self`).

### Step 2 — Service support: client-supplied ids and conflict copies
**Model:** opus — touches the shared write path every REST endpoint already uses.

Modify `backend/src/evertold/journals/service.py`:

**2a.** Give `create_entry` an optional client id. Add a keyword-only parameter
`entry_id: str | None = None` (place it first in the keyword block, before `title`) and pass
it into the constructor:

```python
    entry = Entry(
        # Phase-5 clients mint a UUIDv7 offline and the server accepts it as-is, so a row
        # keeps one identity from the first keystroke through the sync that lands it (see
        # models/base.py:new_id). None falls through to the column default.
        **({"id": entry_id} if entry_id is not None else {}),
        journal_id=journal_id,
        ...
    )
```

**2b.** Add `create_conflict_copy` at the end of the module:

```python
def create_conflict_copy(session: Session, entry: Entry, *, fields: dict[str, Any]) -> Entry:
    """Store a losing offline edit beside the winner instead of merging it away.

    CLAUDE.md: "Nothing in sync may overwrite an entry body destructively." The server row
    the client raced is left completely untouched — this only *adds* a row.

    The copy is `private` and `draft` on purpose, and that is load-bearing rather than
    cautious: `visible_entry_filter` has no steward branch, and its viewer branch excludes
    both drafts and private entries, so a conflict copy is reachable by the Journaler alone
    through the `is_journaler` leg. Half-finished text never reaches a reader because two
    devices disagreed.
    """
    copy = Entry(
        journal_id=entry.journal_id,
        title=fields.get("title", entry.title),
        body=fields.get("body", entry.body),
        status=EntryStatus.draft,
        visibility=Visibility.private,
        occurred_precision=fields.get("occurred_precision", entry.occurred_precision),
        occurred_start=fields.get("occurred_start", entry.occurred_start),
        occurred_end=fields.get("occurred_end", entry.occurred_end),
        era_label=fields.get("era_label", entry.era_label),
        answered_prompt_id=entry.answered_prompt_id,
        conflict_of_entry_id=entry.id,
    )
    session.add(copy)
    session.commit()
    logger.info("Stored conflict copy %s of entry %s", copy.id, entry.id)
    return copy
```

**2c.** Export the patchable-field set for the sync layer by adding a module-level alias right
after `_PATCHABLE_FIELDS`:

```python
# Public alias: the sync push path filters op payloads against the same set the router does.
PATCHABLE_FIELDS = _PATCHABLE_FIELDS
```

### Step 3 — Pull
**Model:** opus — cursor correctness is the one thing that silently loses data; a skipped rev is invisible forever.

Create `backend/src/evertold/sync/service.py` with the module docstring and `pull`:

```python
"""The sync protocol's two halves: cursor-paged pull, and idempotent op push.

Every write goes through `evertold.journals.service`, never the ORM directly, so the push
path inherits the journaler-only rule, the trash guard, and share validation rather than
restating them. Reads compose `visible_entry_filter`, exactly as list/get/export do.
"""

import logging
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from evertold.journals import service
from evertold.journals.visibility import visible_entry_filter
from evertold.models import Entry, Grant, Journal, SyncOp, Visibility

logger = logging.getLogger(__name__)


def _reachable_journal_ids(person_id: str) -> sa.ScalarSelect[str]:
    """Journals the caller writes or holds a grant on.

    Scoping the pull sweep to these keeps a tombstone from ever naming a row in a journal
    the caller has no relationship with — the id itself would otherwise be a (small) leak.
    """
    return (
        sa.select(Journal.id)
        .outerjoin(Grant, sa.and_(Grant.journal_id == Journal.id, Grant.person_id == person_id))
        .where(sa.or_(Journal.journaler_person_id == person_id, Grant.person_id == person_id))
        .scalar_subquery()
    )


def pull(
    session: Session, person_id: str, *, cursor: int = 0, limit: int = 200
) -> tuple[list[Entry], list[Entry], int, bool]:
    """Rows with `rev > cursor`, split into (visible, tombstoned, new_cursor, has_more).

    One `rev`-ordered query, partitioned in Python. Two separately-paged queries (one for
    live rows, one for tombstones) could each stop at a different rev, and any row between
    the two stopping points would be skipped by the next cursor and never seen again.

    `limit + 1` is fetched so truncation is detectable; `new_cursor` is then pinned to the
    last row actually returned, never to the row that was cut.
    """
    rows = list(
        session.execute(
            sa.select(Entry)
            .where(Entry.rev > cursor, Entry.journal_id.in_(_reachable_journal_ids(person_id)))
            .order_by(Entry.rev)
            .limit(limit + 1)
        ).scalars()
    )

    has_more = len(rows) > limit
    page = rows[:limit]
    if not page:
        return [], [], cursor, False

    # Re-run the predicate over just this page rather than as a second full query: the set
    # is already bounded by `limit`, and one ordering query is what keeps the cursor honest
    # (see docstring).
    visible_ids = set(
        session.execute(
            sa.select(Entry.id).where(
                Entry.id.in_([row.id for row in page]), visible_entry_filter(person_id)
            )
        ).scalars()
    )

    live = [row for row in page if row.id in visible_ids and row.deleted_at is None]
    gone = [row for row in page if row.id not in visible_ids or row.deleted_at is not None]
    return live, gone, page[-1].rev, has_more
```

### Step 4 — Push
**Model:** opus — idempotency and the conflict rule; a bug here duplicates or destroys memories.

Append to `backend/src/evertold/sync/service.py`:

```python
# Payload keys `create` accepts, mapped onto create_entry's keyword arguments.
_CREATE_FIELDS = frozenset(
    {
        "title",
        "body",
        "visibility",
        "occurred_precision",
        "occurred_start",
        "occurred_end",
        "era_label",
    }
)

_REJECTABLE = (
    service.NotFoundError,
    service.ForbiddenError,
    service.ConflictStateError,
    service.InvalidShareTargetError,
)


@dataclass(frozen=True)
class OpOutcome:
    """What one op did, before the router turns it into a `SyncOpResult`."""

    status: str
    entry: Entry | None = None
    conflict_entry: Entry | None = None
    detail: str | None = None


def _coerce(payload: dict[str, Any], keys: frozenset[str]) -> dict[str, Any]:
    """Keep only the keys this action may set.

    Pydantic validated the envelope, not the free-form payload, so an unexpected key must
    be dropped here rather than reach `setattr` on the model.
    """
    return {key: value for key, value in payload.items() if key in keys}


def _apply_one(session: Session, person_id: str, op: Any) -> OpOutcome:
    """Dispatch one op onto the shared service layer. Caller owns the SyncOp ledger row."""
    if op.action == "create":
        # A create whose row already exists is a replay whose ledger row was lost (or a
        # client retrying under a fresh op_id after a dropped response). Returning the
        # existing row is the only answer that cannot produce two entries for one memory.
        existing = session.get(Entry, op.entity_id)
        if existing is not None:
            return OpOutcome("duplicate", existing)
        journal_id = op.payload.get("journal_id")
        if not isinstance(journal_id, str):
            return OpOutcome("rejected", detail="We couldn't find that journal.")
        entry = service.create_entry(
            session,
            person_id,
            journal_id,
            entry_id=op.entity_id,
            **_coerce(op.payload, _CREATE_FIELDS),
        )
        return OpOutcome("applied", entry)

    if op.action == "update":
        entry = service.get_entry(session, person_id, op.entity_id)
        fields = _coerce(op.payload, service.PATCHABLE_FIELDS)
        # The conflict rule, and the only place base_rev matters. publish/trash/restore/
        # visibility are idempotent state-sets, so a stale rev tells us nothing there.
        if op.base_rev is not None and entry.rev != op.base_rev:
            copy = service.create_conflict_copy(session, entry, fields=fields)
            logger.info(
                "Conflict on entry %s (base_rev=%s, server rev=%s) -> copy %s",
                entry.id,
                op.base_rev,
                entry.rev,
                copy.id,
            )
            return OpOutcome("conflict", entry, copy)
        return OpOutcome(
            "applied", service.update_entry(session, person_id, op.entity_id, fields=fields)
        )

    if op.action == "publish":
        return OpOutcome("applied", service.publish_entry(session, person_id, op.entity_id))

    if op.action == "trash":
        return OpOutcome("applied", service.trash_entry(session, person_id, op.entity_id))

    if op.action == "restore":
        return OpOutcome("applied", service.restore_entry(session, person_id, op.entity_id))

    entry = service.set_visibility(
        session,
        person_id,
        op.entity_id,
        visibility=Visibility(op.payload.get("visibility", Visibility.standing)),
        audience_ids=op.payload.get("audience_ids") or [],
        person_ids=op.payload.get("person_ids") or [],
    )
    return OpOutcome("applied", entry)


def push(
    session: Session, person_id: str, device_session_id: str, ops: list[Any]
) -> list[OpOutcome]:
    """Apply ops in order, recording every op id in `sync_op`.

    Per-op rather than one batch transaction: an op that can never succeed must not roll
    back the ops around it, and the client is told about each independently.
    """
    outcomes: list[OpOutcome] = []
    for op in ops:
        if session.get(SyncOp, op.op_id) is not None:
            # Replay-safe forever (ARCHITECTURE §Sync): the ledger is never purged, so an
            # op the client keeps retrying after a lost response is a no-op, not a second
            # entry.
            outcomes.append(OpOutcome("duplicate", session.get(Entry, op.entity_id)))
            continue

        try:
            outcome = _apply_one(session, person_id, op)
        except _REJECTABLE as exc:
            session.rollback()
            logger.info("Rejected op %s (%s): %s", op.op_id, type(exc).__name__, exc)
            outcome = OpOutcome("rejected", detail=str(exc))

        # Ledger every settled op, rejected ones included: re-running a rejection on the
        # next push would only produce the same rejection, and the client has already
        # dropped it.
        session.add(SyncOp(id=op.op_id, device_session_id=device_session_id))
        session.commit()
        outcomes.append(outcome)

    return outcomes
```

Add `from dataclasses import dataclass` to the imports.

> **Note for the implementer:** the `journals.service` functions commit internally, so
> `_apply_one` returns with its effect already committed and the `SyncOp` insert is a second
> commit. That window is only observable if the process dies between the two, and a replay
> would then re-apply — which is harmless for update/publish/trash/restore (idempotent) and
> caught for `create` by the `session.get(Entry, op.entity_id)` guard. Do **not** refactor
> `journals/service.py` to flush-instead-of-commit unless a test in the table below actually
> demands it.

### Step 5 — Router and registration
**Model:** sonnet — thin wiring modeled directly on `api/entries.py`.

Create `backend/src/evertold/api/sync.py`:

```python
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
```

Register it in `backend/src/evertold/api/__init__.py`: add
`from evertold.api.sync import router as sync_router` and
`api_router.include_router(sync_router)` after the entries router.

### Step 6 — Backend tests
**Model:** haiku — fully specified by the Tests table; pytest and the existing fixtures catch every mistake.

Create `backend/tests/test_sync_api.py`. Use the `client` + `app_db` fixture pair together (the
docstring in `conftest.py` requires it), and reuse the sign-in / journaler-setup helpers that
[tests/test_entries_api.py](backend/tests/test_entries_api.py) already uses — match that file's
setup style exactly rather than inventing a new one.

## Tests

| Test name | Setup | Expected result |
|---|---|---|
| `test_pull_from_zero_returns_all_the_journalers_entries` | Journaler with 3 entries | 3 in `entries`, 0 tombstones, `new_cursor` == max rev, `has_more` false |
| `test_pull_with_cursor_returns_only_newer_revs` | Pull to get a cursor, PATCH one entry, pull again | Exactly 1 entry returned; `new_cursor` > previous cursor |
| `test_pull_returns_a_trashed_entry_as_a_tombstone` | Trash an entry, pull from 0 | Its id is in `tombstones`, absent from `entries` |
| `test_pull_hides_another_journalers_entries_entirely` | Two journalers, one entry each | Neither id appears in the other's `entries` **or** `tombstones` |
| `test_pull_gives_a_viewer_a_tombstone_for_a_newly_private_entry` | Viewer with a grant + default audience; journaler publishes an entry, viewer pulls, journaler sets it private, viewer pulls again | The id is in the viewer's `tombstones`, and the body text appears nowhere in the second response body |
| `test_pull_paging_advances_without_skipping_a_rev` | 5 entries, `limit=2`, loop until `has_more` is false | Union of all pages == all 5 ids, no id seen twice |
| `test_pull_on_an_exhausted_cursor_returns_it_unchanged` | Pull twice with no writes between | Second call: both lists empty, `new_cursor` equals the cursor sent, `has_more` false |
| `test_push_create_uses_the_client_supplied_id` | `create` op with a client UUIDv7 `entity_id` and `payload.journal_id` | `applied`; `GET /api/entries/{that id}` returns the entry |
| `test_push_replaying_the_same_op_id_is_a_duplicate` | Push the identical create op twice | Second result is `duplicate`; exactly **one** entry row exists in the journal |
| `test_push_create_replayed_under_a_new_op_id_returns_the_same_row` | Push create, then a **different** `op_id` with the same `entity_id` | `duplicate`, and the returned entry id matches the original |
| `test_push_update_with_matching_base_rev_applies` | Create, read its rev, push `update` with that `base_rev` | `applied`; body updated; rev advanced; **no** row with `conflict_of_entry_id` set |
| `test_push_update_with_stale_base_rev_makes_a_conflict_copy` | Create, PATCH via REST (rev advances), push `update` with the **old** base_rev and a different body | `conflict`; winner's body is the REST body (unchanged); `conflict_entry` has the op's body, `status == "draft"`, `visibility == "private"`, `conflict_of_entry_id` == winner id |
| `test_push_update_with_null_base_rev_skips_the_conflict_check` | Push `update` with `base_rev` omitted | `applied`; no conflict copy created |
| `test_push_conflict_copy_is_invisible_to_a_viewer` | Produce a conflict copy, then pull as a granted viewer | The copy's id appears in neither `entries` nor `tombstones`... (it is in a reachable journal, so assert it is **not** in `entries` and its body is absent from the response) |
| `test_push_op_on_a_foreign_journal_is_rejected` | Journaler A pushes an update for Journaler B's entry | `rejected` with a `detail`; B's entry unchanged |
| `test_push_rejected_op_does_not_block_the_ops_behind_it` | Batch of 3: valid, invalid, valid | Results are `applied`, `rejected`, `applied`; both valid effects are on the server |
| `test_push_rejected_op_is_ledgered_and_not_retried` | Push a rejected op twice with the same `op_id` | Second result is `duplicate`, not a second `rejected` |
| `test_push_trash_and_restore_round_trip` | `trash` op then `restore` op | Both `applied`; `deleted_at` is None at the end; rev advanced twice |
| `test_push_empty_op_list_is_a_no_op` | `{"ops": []}` | 200 with `results == []` |
| `test_push_requires_a_signed_in_person` | Push with no session cookie | 401 |
| `test_pull_requires_a_signed_in_person` | Pull with no session cookie | 401 |

## Verification

```sh
cd backend && uv run pytest tests/test_sync_api.py -x -q
cd backend && uv run pytest -x -q                       # full suite; test_migrations must stay green
cd backend && uv run ruff check src tests && uv run ruff format --check src tests
```

Manual smoke against `just dev-api` with `EVERTOLD_DEV_SEED=1` (grab the session cookie from
the browser devtools first):

```sh
curl -s -X POST localhost:8000/api/sync/pull -H 'content-type: application/json' \
  -b "$COOKIE" -d '{"cursor":0}' | python -m json.tool
```

Expect `entries`, `tombstones`, `new_cursor`, `has_more`. Re-run with the returned
`new_cursor` and confirm both lists come back empty and `new_cursor` is unchanged.
