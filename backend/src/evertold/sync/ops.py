"""The sync push protocol's vocabulary and op-envelope shape.

A leaf module by design: it imports nothing from `evertold`, so both the domain
(`sync/service.py`) and the API schema layer (`api/schemas/sync.py`) can depend on it
without either depending on the other. The dispatcher in `sync/service.py` reads six
attributes off every op and previously took them as `Any`; `OpEnvelope` is the smallest
type that describes exactly those six.
"""

from typing import Any, Literal, Protocol, runtime_checkable

SyncEntity = Literal["entry", "prompt", "fact", "reaction"]

# Verbs legal per entity (the server rejects an illegal pairing as `rejected`, not 422 —
# a malformed-but-well-typed op must not take the rest of the batch down with it):
#   entry:  create, update, publish, trash, restore, set_visibility
#   prompt: create, update, withdraw, skip, snooze, reorder, answer, retire
#           (update {text} and withdraw {withdrawn} are the asker's; withdraw is one
#            desired-state verb for the same reason reaction set is)
#   fact:   create, update, trash, restore, confirm
#   reaction: set   (payload {entry_id, emoji, on} — one verb carrying the desired state, see
#                    plans/entry-reactions/strategy-entry-reactions.md)
# The per-entity split is enforced at runtime by `sync/service.py`'s `_ENTRY_ACTIONS` /
# `_PROMPT_ACTIONS` / `_FACT_ACTIONS` / `_REACTION_ACTIONS` frozensets; this union is the
# wire vocabulary.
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
    "withdraw",
    "confirm",
    "set",
]


@runtime_checkable
class OpEnvelope(Protocol):
    """One client intent, as the sync dispatcher reads it.

    Structural rather than the concrete `api.schemas.sync.SyncOpIn`: no module outside
    `evertold/api/` imports `evertold.api.*`, and the domain layer must not become the
    first exception. `SyncOpIn` satisfies this by shape, checked by
    `tests/test_sync_conventions.py`.

    Every member is a read-only property, deliberately. A protocol member declared as a
    bare attribute is invariant, so an implementer whose field type is merely *narrower*
    would not satisfy it; read-only properties are covariant, which is what admits a
    Pydantic model whose `op_id` carries `min_length`/`max_length` constraints.

    `payload` stays `dict[str, Any]` on purpose. Pydantic validates the envelope, never the
    payload — `sync/service.py::_coerce` and `_coerce_fact` are the payload's guard, and
    typing it would duplicate a per-action shape that lives in those functions.
    """

    @property
    def op_id(self) -> str:
        """Idempotency key, never server-generated. Ledgered in `SyncOp` after the op settles."""

    @property
    def entity(self) -> SyncEntity: ...

    @property
    def entity_id(self) -> str:
        """Client-minted UUIDv7, present on every action including `create`."""

    @property
    def action(self) -> SyncAction: ...

    @property
    def payload(self) -> dict[str, Any]: ...

    @property
    def base_rev(self) -> int | None:
        """Only meaningful for entry `update`. None skips the conflict check entirely."""
