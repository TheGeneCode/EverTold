"""Schemas for the offline mirror's pull/push sync protocol."""

from typing import Any, Literal

from pydantic import BaseModel, Field

from evertold.api.schemas.entries import EntryOut
from evertold.api.schemas.facts import LifeFactOut
from evertold.api.schemas.prompts import PromptOut
from evertold.api.schemas.reactions import ReactionOut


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


# Verbs legal per entity (the server rejects an illegal pairing as `rejected`, not 422 —
# a malformed-but-well-typed op must not take the rest of the batch down with it):
#   entry:  create, update, publish, trash, restore, set_visibility
#   prompt: create, skip, snooze, reorder, answer, retire
#   fact:   create, update, trash, restore, confirm
#   reaction: set   (payload {entry_id, emoji, on} — one verb carrying the desired state, see
#                    plans/entry-reactions/strategy-entry-reactions.md)
SyncAction = Literal[
    "create",
    "update",
    "publish",
    "trash",
    "restore",
    "set_visibility",
    "skip",
    "snooze",
    "reorder",
    "answer",
    "retire",
    "confirm",
    "set",
]


class SyncOpIn(BaseModel):
    """One client intent. `op_id` is the idempotency key and is never server-generated."""

    op_id: str = Field(min_length=1, max_length=36)
    entity: Literal["entry", "prompt", "fact", "reaction"]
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
