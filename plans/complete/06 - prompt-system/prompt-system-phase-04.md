# Plan: Prompt Engine — Phase 4: Backend multi-entity sync

## Phase Context

Phase 4 of 7. Phases 2–3 gave a working prompt domain + cadence entirely server-side. This
phase is the load-bearing generalization: the sync stack is **entry-only** today
(`SyncOpIn.entity: Literal["entry"]`, `pull` returns only entries), and prompts must ride the
same cursor-honest pull and idempotent push so the Journaler can answer/skip/snooze/compose
**offline**. It also makes entry `create` mark its answered prompt in one transaction. Run
after `prompt-system-phase-03.md`; the frontend half is phase 5. See
`strategy-prompt-system.md` (D8: Journaler-only prompt sync; D7: atomic answer link). This is
the highest-risk phase — the invariants are cursor-can-never-skip-a-row, idempotent-forever,
and never-lose-a-write. Sized for one `/implement-plan` session; re-run on interrupt.

## Context

`rev` is a **global monotonic** counter (single `rev_counter` row, `next_rev`), so entries and
prompts share one rev sequence. That is the gift that makes this clean: one cursor watermark
can page both tables if pull merges them **in rev order**. The push path already dispatches per
op with a `sync_op` ledger; it only needs to branch on `op.entity`.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Pull cursor-honesty pattern | `backend/src/evertold/sync/service.py` `pull` (limit+1, pin cursor to last returned) |
| Push per-op + ledger + `_REJECTABLE` | `backend/src/evertold/sync/service.py` `push`, `_apply_one` |
| Prompt service (dispatch targets) | `backend/src/evertold/prompts/service.py` (all transitions) |
| Entry create | `backend/src/evertold/journals/service.py` `create_entry`, `_CREATE_FIELDS` in `sync/service.py` |
| Sync schemas | `backend/src/evertold/api/schemas.py` (`SyncOpIn`, `SyncPullOut`, `SyncOpResult`, `PromptOut` from phase 3) |
| Reachable-journals subquery | `sync/service.py` `_reachable_journal_ids` |

## Approach

Generalize the pull return into a small `PullPage` dataclass carrying `entries`, `prompts`,
and `tombstones` (both entity kinds), plus `new_cursor`/`has_more`. Fetch entries and prompts
each with `rev > cursor` ordered by rev, **merge and sort by rev**, take the first `limit`, and
pin `new_cursor` to the last row's rev of the merged page — preserving the exact one-ordering
guarantee the current entry-only pull relies on. Prompts pull to the **Journaler only** (their
own journal); a retired/soft-deleted prompt becomes a tombstone for that Journaler just as a
viewer-invisible entry does. Push branches on `op.entity`: entries keep today's path; prompts
dispatch to the phase-2 service. Entry `create` gains `answered_prompt_id`, and when present the
server marks that prompt `answered` in the same transaction (D7) — no separate op to lose.

## Implementation Steps

### Step 1 — Pull sweeps entries + prompts by rev
**Model:** opus — the cursor invariant; a merge bug silently drops a memory.
In `backend/src/evertold/sync/service.py`:
- Add `@dataclass(frozen=True) class PullPage: entries: list[Entry]; prompts: list[Prompt];
  entry_tombstones: list[Tombstone]; prompt_tombstones: list[Tombstone]; new_cursor: int;
  has_more: bool` (where `Tombstone` is a tiny `(id, rev)` frozen dataclass).
- Rewrite `pull` to:
  1. Fetch `Entry` rows `rev > cursor` in reachable journals, ordered by rev, `limit+1`.
  2. Fetch `Prompt` rows `rev > cursor` where `journal.journaler_person_id == person_id`
     (Journaler-only; join or subquery), ordered by rev, `limit+1`.
  3. Tag each row with its kind, merge into one list, sort by `rev`, take `limit`, set
     `has_more = (len(merged_before_trim) > limit)`, `new_cursor = merged[-1].rev`.
  4. Partition entries via `visible_entry_filter` (unchanged) into live/tombstone. For
     prompts: live = not deleted; tombstone = `deleted_at is not None` (retired). A prompt the
     Journaler owns is always visible to them, so the only prompt-tombstone case is retirement.
  5. Return `PullPage`. Keep the docstring's cursor-honesty explanation, extended to the merge.
- Update the router `api/sync.py` `pull` to build the new `SyncPullOut` (Step 3).

### Step 2 — Push dispatches on entity; prompt actions
**Model:** opus — touches idempotency ledger + a synced invariant table.
In `sync/service.py`:
- `_apply_one` first branches on `op.entity`:
  - `"entry"` → the existing entry dispatch (unchanged), except `create` now passes
    `answered_prompt_id` (Step 4).
  - `"prompt"` → `_apply_prompt_op(session, person_id, op)`:
    - `create` → `prompts.service.compose_custom(journal_id from payload, text=payload["text"],
      author_person_id=person_id)` using `op.entity_id` as the row id (extend `compose_custom`
      to accept an optional `prompt_id`); replay-safe like entry create (if the id exists,
      return `duplicate`).
    - `skip` → `skip_prompt`; `snooze` → `snooze_prompt(until=payload["snooze_until"])`;
      `reorder` → `reorder_custom(position=payload["position"])`;
      `answer` → `answer_prompt(entry_id=payload["entry_id"])` (see Step 4 — usually redundant
      with the entry-create link, kept for explicitness/idempotency);
      `retire` → `retire_prompt`.
    - All wrapped so `_REJECTABLE` domain exceptions (NotFound/Forbidden/ConflictState) →
      `rejected`, exactly as entries do.
- `OpOutcome` gains an optional `prompt: Prompt | None` field; the router serializes whichever
  is set.

### Step 3 — Sync schemas generalized
**Model:** sonnet — schema surface, well specified, validator-backed.
In `api/schemas.py`:
- `SyncOpIn.entity: Literal["entry", "prompt"]`.
- Extend `SyncAction` with prompt verbs: add `"skip", "snooze", "reorder", "answer", "retire"`
  (keep `create`, `update` shared). Document which verbs are legal per entity in the docstring
  (server rejects an illegal pairing as `rejected`).
- `SyncPullOut`: add `prompts: list[PromptOut]` and split tombstones into
  `entry_tombstones` / `prompt_tombstones` (both `list[TombstoneOut]`) — **or** keep one
  `tombstones` list but add a `entity` field to `TombstoneOut`. Prefer the split (clearer
  client apply); update the field doc.
- `SyncOpResult`: add `prompt: PromptOut | None = None` (present for applied/duplicate prompt
  ops), alongside the existing `entry`.
- `EntryCreate` / the create payload: allow `answered_prompt_id: str | None = None`.

### Step 4 — Entry create marks the prompt answered (atomic)
**Model:** opus — cross-entity write inside one transaction; the answer-link invariant.
- `journals/service.py` `create_entry`: add param `answered_prompt_id: str | None = None`; set
  it on the `Entry`; **before commit**, if it is not None, load that prompt (must belong to the
  same journal, else raise `InvalidShareTargetError` → rejected) and set `state=answered`. One
  commit covers both rows.
- `sync/service.py` `_CREATE_FIELDS`: add `"answered_prompt_id"`; `_coerce` treats it as a
  plain string field (add to a string set or leave as passthrough — it is nullable, not in
  `_NON_NULLABLE`).
- Result: answering offline = one entry `create` op carrying `answered_prompt_id`; the prompt
  flips server-side atomically, and the flip syncs back on the next pull. The explicit prompt
  `answer` op (Step 2) remains available and idempotent for belt-and-braces.

## Tests

Extend `backend/tests/test_sync_api.py` and add `backend/tests/test_sync_prompts.py`. Reuse
`login_as`, `make_journal`, `make_prompt`, `make_reservoir_prompt`.

| Test | Setup | Expected result |
|---|---|---|
| `test_pull_merges_entry_and_prompt_by_rev` | interleave entry/prompt writes | one page ordered by rev; `new_cursor` = last row's rev; both kinds present |
| `test_pull_cursor_never_skips` | writes > limit, page twice | union of both pages = all rows, none missing at the boundary |
| `test_pull_prompts_journaler_only` | prompt in journal A; viewer of A pulls | viewer gets the entry stream but **no** prompt rows |
| `test_pull_retired_prompt_tombstoned` | retire a prompt | Journaler's next pull lists it under prompt_tombstones, not prompts |
| `test_push_prompt_skip_applied` | offered prompt, push `{entity:prompt, action:skip}` | `applied`; prompt `state=skipped` |
| `test_push_prompt_compose_creates` | push `{entity:prompt, action:create, payload:{journal_id,text}}` | new custom pile prompt with the op's entity_id; replay → `duplicate` |
| `test_push_prompt_snooze` | push snooze with future `snooze_until` | applied; past/naive → `rejected` |
| `test_answer_via_entry_create_marks_prompt` | offered prompt, push entry `create` with `answered_prompt_id` | entry has the link; prompt `state=answered`; one rev each |
| `test_answer_wrong_journal_rejected` | `answered_prompt_id` from another journal | op `rejected`, no partial write |
| `test_prompt_op_illegal_pairing_rejected` | `{entity:prompt, action:publish}` | `rejected`, neighbours still apply |
| `test_prompt_op_idempotent_replay` | replay a settled prompt op_id | `duplicate`, no second effect |

## Verification

```
cd backend && uv run pytest tests/test_sync_api.py tests/test_sync_prompts.py tests/test_sync_conventions.py -x -q
cd backend && uv run ruff check src tests && uv run ruff format --check src tests
```
Confirm the full backend suite stays green (the pull shape changed): `cd backend && uv run pytest -x -q`.
