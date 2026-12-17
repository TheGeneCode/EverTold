"""Schemas for the offline mirror's pull/push sync protocol."""

from typing import Any, Literal

from pydantic import BaseModel, Field

from evertold.api.schemas.entries import EntryOut
from evertold.api.schemas.facts import LifeFactOut
from evertold.api.schemas.prompts import PromptOut
from evertold.api.schemas.reactions import ReactionOut
from evertold.sync.ops import SyncAction, SyncEntity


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
    # mirror design relies on being cheap.
    cursor: int = Field(default=0, ge=0)
    limit: int = Field(default=200, ge=1, le=1000)
    # A client that can reset its cursor says so. Without it the server never sends `resync`,
    # because an older client would drop the `new_cursor: 0` page as stale and never advance.
    resync_ok: bool = False
    # The last `resync_rev` this client received (0 if none). Every non-final page of a restart
    # from 0 ends below the marker, so without this echo the server cannot tell "already
    # restarting for this marker" from "stale cursor" and would resync page 2 forever. Omitting
    # it only ever over-resyncs, never under-resyncs.
    resync_seen: int = Field(default=0, ge=0)


class SyncPullOut(BaseModel):
    entries: list[EntryOut]
    prompts: list[PromptOut]
    facts: list[LifeFactOut]
    reactions: list[ReactionOut]
    # Split by entity rather than one list carrying an `entity` tag: it makes each side of
    # the client's mirror-apply pass a plain iteration, not a filter.
    entry_tombstones: list[TombstoneOut]
    prompt_tombstones: list[TombstoneOut]
    fact_tombstones: list[TombstoneOut]
    reaction_tombstones: list[TombstoneOut]
    # The highest rev the client may now claim to hold. Never advanced past a row that
    # was cut by the limit, or the skipped rows would be invisible forever.
    new_cursor: int
    has_more: bool
    # Every journal the caller can reach at pull time; the client prunes mirror rows from any
    # journal not listed.
    journal_ids: list[str]
    # The caller's reach changed after its cursor: drop the cursor to `new_cursor` (0) and pull
    # again. Only ever sent to a client that asked with `resync_ok`. See `sync/reach.py`.
    resync: bool
    # The reach marker this page was judged against (0 without `resync_ok`), on every page
    # including the resync page itself. The client stores it and echoes it as `resync_seen`.
    resync_rev: int


class SyncOpIn(BaseModel):
    """One client intent. `op_id` is the idempotency key and is never server-generated."""

    op_id: str = Field(min_length=1, max_length=36)
    entity: SyncEntity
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
    # `rejected` op whose target does not exist. Exactly one of `entry`/`prompt`/`fact`/
    # `reaction` is set, matching the op's `entity` — except `reaction`, which is also null on
    # an applied clear that had nothing to clear.
    entry: EntryOut | None = None
    # Only on `conflict`: the private draft copy holding the losing text.
    conflict_entry: EntryOut | None = None
    prompt: PromptOut | None = None
    fact: LifeFactOut | None = None
    reaction: ReactionOut | None = None
    # Only on `rejected`: plain-language copy, logged client-side, never shown as a dialog.
    detail: str | None = None


class SyncPushOut(BaseModel):
    results: list[SyncOpResult]
