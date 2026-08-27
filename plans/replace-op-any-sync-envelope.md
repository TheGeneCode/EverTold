# Plan: Typed sync op envelope (`op: Any` → `OpEnvelope` Protocol)

## Context

`backend/src/evertold/sync/service.py` threads `op: Any` through six functions and
`ops: list[Any]` through `push`. The router at `backend/src/evertold/api/sync.py` already
validates every one of those objects as `SyncOpIn`, so the type information exists — it is
just discarded at the domain boundary. The dispatcher is the densest attribute-access site
in the backend (`op.action`, `op.entity`, `op.entity_id`, `op.payload`, `op.base_rev`,
`op.op_id`), so a reader or agent working there has no signal at all about what an op is.
This makes the envelope typed. **No behaviour changes**: `payload` stays `dict[str, Any]`
by design, and every runtime code path is untouched.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| The six `op: Any` sites + `ops: list[Any]` | `backend/src/evertold/sync/service.py` (lines 558, 653, 709, 731, 776, 866) |
| The Pydantic envelope the router validates | `backend/src/evertold/api/schemas/sync.py::SyncOpIn` |
| Current home of `SyncAction` Literal (to be moved) | `backend/src/evertold/api/schemas/sync.py` lines ~50–70 |
| Schema re-export surface | `backend/src/evertold/api/schemas/__init__.py` |
| Router call site (`payload.ops` is a `list[SyncOpIn]`) | `backend/src/evertold/api/sync.py::push` |
| Home for the conformance tests | `backend/tests/test_sync_conventions.py` |
| Only test that calls `push()` directly (constructs `SyncOpIn`) | `backend/tests/test_sync_push_bulk.py` |
| Per-entity verb sets the Protocol's `SyncAction` must stay consistent with | `backend/src/evertold/sync/service.py` lines 356–367 |

## Approach

A structural `Protocol`, not the Pydantic model. **No module outside `evertold/api/`
imports `evertold.api.*`** — verified by grep across the whole backend — so importing
`SyncOpIn` into `sync/service.py` would be the first inversion of that layering and would
drag the API schema package (and its `EntryOut`/`PromptOut`/`LifeFactOut`/`ReactionOut`
transitive imports) into the domain layer.

Instead a new leaf module `backend/src/evertold/sync/ops.py` owns both the vocabulary
(`SyncEntity`, `SyncAction`) and the `OpEnvelope` Protocol, and imports nothing from the
project. `api/schemas/sync.py` then imports the Literals from it — api → domain, the
direction the codebase already runs. That keeps one source of truth for the verb list
rather than duplicating the Literal.

Two typing details are load-bearing and must not be "simplified" during implementation:

1. **Protocol members are read-only `@property`, never bare attribute annotations.** A
   protocol declared with `entity: SyncEntity` as an attribute is *invariant*, so any
   implementer whose field type is not exactly identical fails the check. Read-only
   properties are covariant, which is what lets a Pydantic model with narrower field types
   satisfy it.
2. **`push` takes `Sequence[OpEnvelope]`, not `list[OpEnvelope]`.** `list` is invariant, so
   the router's `list[SyncOpIn]` would not be assignable to `list[OpEnvelope]`. `Sequence`
   is covariant and `push` only iterates.

The Protocol is named `OpEnvelope`, **not** `SyncOp` — `SyncOp` is already the ledger ORM
model imported into `sync/service.py` from `evertold.models`.

Rejected: adding mypy/pyright to the toolchain (a whole-backend job, out of scope here);
conformance is enforced instead by two tests in the existing suite.

## Implementation Steps

**Model profile:** 1 opus · 2 sonnet · 0 haiku — assumes `/implement-plan` runs on Sonnet;
`opus` steps escalate to a subagent.

---

### Step 1 — Create the leaf module `sync/ops.py`
**Model:** opus — Protocol variance rules are a silent-failure class: a wrong declaration still imports, still runs, and only mis-types.

Create `backend/src/evertold/sync/ops.py` with exactly this content. It must import
**nothing** from `evertold` — it is a leaf that both the domain service and the API schema
layer depend on.

```python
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
#   prompt: create, skip, snooze, reorder, answer, retire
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
```

Note: the import line above is missing `Literal` — write it as
`from typing import Any, Literal, Protocol, runtime_checkable`. Ruff's F821 would catch
the omission, but write it correctly the first time.

Ruff rules in scope are `E, F, W, I, UP, B, SIM` with `line-length = 100` and
double quotes; the docstring-only property bodies above are valid (a docstring is the
body — no `...` needed after one).

---

### Step 2 — Point `api/schemas/sync.py` at the domain vocabulary
**Model:** sonnet — mechanical import move with an exact target, caught by ruff + the existing sync API suite.

Edit `backend/src/evertold/api/schemas/sync.py`:

1. Delete the `SyncAction = Literal[...]` block **and the verbs-per-entity comment block
   directly above it** (they moved verbatim into `sync/ops.py` in Step 1).
2. Add the import: `from evertold.sync.ops import SyncAction, SyncEntity`.
3. In `SyncOpIn`, change `entity: Literal["entry", "prompt", "fact", "reaction"]` to
   `entity: SyncEntity`. Leave `action: SyncAction` as-is (it now resolves to the imported
   Literal).
4. Leave `Literal` imported from `typing` — `TombstoneOut` is unaffected but
   `SyncOpResult.status` still uses `Literal[...]`, so the import stays. Ruff F401 will
   flag it if that turns out to be wrong; do not pre-emptively remove it.

Do **not** change any field constraint (`min_length`, `max_length`, `default_factory`) —
the wire schema and its OpenAPI output must be byte-identical.

Then check `backend/src/evertold/api/schemas/__init__.py`: if it re-exports `SyncAction`,
that re-export keeps working unchanged (same name, new definition site). Only touch it if
it imports `SyncAction` from a path that no longer defines it.

---

### Step 3 — Replace every `Any` op annotation in `sync/service.py`
**Model:** opus — six signature changes across a 908-line dispatcher plus the `list`→`Sequence` variance fix; a wrong `Sequence` import or a missed site is invisible without a type checker.

Edit `backend/src/evertold/sync/service.py`. This file is the sync push dispatcher; the
edits are annotation-only and **must not change one line of logic**.

Imports — add near the existing `from dataclasses import dataclass` / `from typing import
Any` block (ruff's `I` rule sorts them; write them in the right group and let
`ruff format` settle the rest):

```python
from collections.abc import Sequence
```

and add to the existing `evertold` import group:

```python
from evertold.sync.ops import OpEnvelope
```

Keep `from typing import Any` — it is still used by `_coerce`, `_coerce_fact`,
`_string_list`, `_parse_snooze_until`, and the `fields: dict[str, Any]` locals.

Change exactly these six signatures (line numbers are from the current file; match on the
signature text, not the number):

| Line | From | To |
|---|---|---|
| 558 | `def _apply_prompt_op(session: Session, person_id: str, op: Any) -> OpOutcome:` | `def _apply_prompt_op(session: Session, person_id: str, op: OpEnvelope) -> OpOutcome:` |
| 653 | `def _apply_fact_op(session: Session, person_id: str, op: Any) -> OpOutcome:` | `def _apply_fact_op(session: Session, person_id: str, op: OpEnvelope) -> OpOutcome:` |
| 709 | `def _visible_reaction_or_none(session: Session, person_id: str, op: Any) -> Reaction \| None:` | `... op: OpEnvelope) -> Reaction \| None:` |
| 731 | `def _apply_reaction_op(session: Session, person_id: str, op: Any) -> OpOutcome:` | `def _apply_reaction_op(session: Session, person_id: str, op: OpEnvelope) -> OpOutcome:` |
| 776 | `def _apply_one(session: Session, person_id: str, op: Any) -> OpOutcome:` | `def _apply_one(session: Session, person_id: str, op: OpEnvelope) -> OpOutcome:` |
| 866 | `session: Session, person_id: str, device_session_id: str, ops: list[Any]` | `session: Session, person_id: str, device_session_id: str, ops: Sequence[OpEnvelope]` |

`_visible_reaction_or_none` (line 709) is included deliberately — it takes the whole op
rather than an id, because a reaction is keyed by the `(entry_id, person_id, emoji)` triple
from the payload rather than by `op.entity_id`.

**`Sequence`, not `list`, on `push`.** `list` is invariant, so the router's
`payload.ops: list[SyncOpIn]` would not satisfy `list[OpEnvelope]`. `push` only iterates
`ops`, so `Sequence` is both correct and sufficient. Do not "fix" this back to `list`.

Add this note to the `push` docstring, after the existing "Per-op rather than one batch
transaction" paragraph:

```
    `ops` is a `Sequence` rather than a `list` on purpose: `list` is invariant, so the
    router's `list[SyncOpIn]` only satisfies the covariant `Sequence[OpEnvelope]`.
```

Also verify — do not change — the following, which are the reason this is annotation-only:
`push` reads `op.op_id`, `op.entity`, `op.entity_id`; `_apply_one` reads `op.entity`,
`op.action`, `op.entity_id`, `op.payload`, `op.base_rev`. All six are `OpEnvelope`
members. Nothing in the file assigns to an op attribute, so the read-only properties cost
nothing.

Finally, confirm no `Any` op annotation survives:
`grep -n "op: Any\|ops: list\[Any\]" backend/src/evertold/sync/service.py` must print
nothing.

---

### Step 4 — Conformance tests
**Model:** sonnet — two short tests against a named module with an exact assertion shape.

Append to `backend/tests/test_sync_conventions.py`. Add to the import block at the top:

```python
from typing import get_protocol_members

from evertold.api.schemas import SyncOpIn
from evertold.sync.ops import OpEnvelope
```

(`typing.get_protocol_members` is new in Python 3.13; `requires-python = ">=3.13"`.)

Then the tests:

```python
def test_sync_op_in_satisfies_op_envelope() -> None:
    """The Pydantic envelope the router validates must satisfy the domain Protocol.

    Nothing else enforces this: the backend toolchain is ruff + pytest with no type
    checker, so without this test the two shapes could drift apart silently and
    `sync/service.py` would be typed against a Protocol nobody implements.
    """
    op = SyncOpIn(op_id="op-1", entity="entry", action="create", entity_id="e-1")

    assert isinstance(op, OpEnvelope)


def test_op_envelope_members_match_the_schema_fields() -> None:
    """Drift in either direction is a failure.

    A field added to `SyncOpIn` that the dispatcher may read must appear on the Protocol,
    and a Protocol member with no backing field would type-check code that crashes at
    runtime.
    """
    assert get_protocol_members(OpEnvelope) == set(SyncOpIn.model_fields)
```

Do not add a `push()`-level behavioural test — `backend/tests/test_sync_push_bulk.py`,
`test_sync_api.py`, `test_sync_facts.py`, `test_sync_prompts.py`, and
`test_sync_reactions.py` already cover the dispatcher, and this change must leave all of
them passing untouched. Their continuing to pass **is** the no-behaviour-change proof.

## Tests

| Test name | Setup | Expected result |
|---|---|---|
| `test_sync_op_in_satisfies_op_envelope` | Construct a minimal `SyncOpIn(op_id="op-1", entity="entry", action="create", entity_id="e-1")` | `isinstance(op, OpEnvelope)` is `True` |
| `test_op_envelope_members_match_the_schema_fields` | None | `get_protocol_members(OpEnvelope) == {"op_id", "entity", "entity_id", "action", "payload", "base_rev"} == set(SyncOpIn.model_fields)` |
| Existing `backend/tests/test_sync_push_bulk.py` (whole file) | Unchanged; calls `push()` directly with `list[SyncOpIn]` | Passes unchanged — proves `Sequence[OpEnvelope]` accepts the router's real argument at runtime and that push behaviour is identical |
| Existing `test_sync_api.py`, `test_sync_facts.py`, `test_sync_prompts.py`, `test_sync_reactions.py`, `test_sync_public_prompts.py`, `test_sync_viewer_prompts.py` | Unchanged | All pass unchanged — the no-behaviour-change gate |

Shared fixtures live in `backend/tests/conftest.py` (`db_session`, used by the rest of
`test_sync_conventions.py`); neither new test needs one.

## Verification

```
cd backend && uv run pytest tests/test_sync_conventions.py -x -q
cd backend && uv run pytest -x -q -k sync
just lint-api          # ruff check + ruff format --check over src tests alembic
just test-api          # full backend suite: pytest -x -q -n auto
```

Manual checks, both of which must hold:

```
grep -rn "op: Any\|ops: list\[Any\]" backend/src/evertold/sync/service.py    # must print nothing
grep -rn "from evertold.api" backend/src/evertold/sync/                      # must print nothing
```

The second guards the layering invariant this plan's whole design rests on: if
`sync/service.py` ends up importing the API schema package, the Protocol was bypassed.

OpenAPI must be unchanged — `SyncOpIn`'s field names, types, constraints and defaults are
identical, only the definition site of the `Literal` moved.
