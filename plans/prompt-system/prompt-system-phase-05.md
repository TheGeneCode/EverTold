# Plan: Prompt Engine — Phase 5: Frontend prompt mirror + sync module

## Phase Context

Phase 5 of 7. Phase 4 made the backend sync carry prompts (pull returns `prompts` +
`prompt_tombstones`; push dispatches on `entity`; entry create marks the answered prompt). This
phase mirrors prompts on the client: a Dexie **version(2)** `prompts` store (already reserved
in `sync/db.ts`), `applyPull` handling the new lists, the outbox/enqueue generalized from the
hardcoded `'entry'` entity, and a `sync/prompts.ts` read/write module so screens read the
mirror and queue prompt writes optimistically. No UI yet — that is phases 6–7. Run after
`prompt-system-phase-04.md`. See `strategy-prompt-system.md`. Sized for one `/implement-plan`
session; re-run on interrupt.

## Context

The whole point of the sync work is that a Journaler can answer/skip/snooze/compose a question
with no connection. That requires prompts in the mirror and prompt writes in the same durable
outbox as entries. The existing outbox/mirror machinery is correct and battle-tested — this
phase **extends** it (parametrizing entity), never forks it.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Dexie schema (version(2) reserved) | `frontend/src/lib/sync/db.ts` (`EvertoldDb`, `MirrorEntry`, `toMirrorEntry`) |
| Pull apply (atomic upsert/tombstone/cursor) | `frontend/src/lib/sync/mirror.ts` `applyPull`, `putEntry`, `wipeMirror` |
| Outbox coalescing/claim | `frontend/src/lib/sync/outbox.ts` `enqueue`, `claim`, `ack`, `recordFailure` |
| Entry read/write module (the pattern) | `frontend/src/lib/sync/entries.ts` |
| Pull/push wire types | `frontend/src/lib/sync/api.ts` (`PullResponse`, `OpResult`), `frontend/src/lib/api/entries.ts` |
| Engine (applies pull, drains outbox) | `frontend/src/lib/sync/engine.ts` |
| ids | `frontend/src/lib/sync/ids.ts` `uuidv7` |

## Approach

Bump Dexie to `version(2)` adding a `prompts` store — additive stores need no upgrade function
(the db.ts comment already says so). Add a `Prompt` wire type + `MirrorPrompt` (with integer
index twins for `is_deleted`, like `MirrorEntry`). Generalize `enqueue`/`OutboxOp` to carry
`entity: 'entry' | 'prompt'` (default `'entry'` so existing callers are untouched) and make
`claim`/coalescing key on entity. Extend `applyPull` to upsert `page.prompts` and delete
`page.prompt_tombstones` inside the same transaction that advances the cursor — atomicity is
the invariant. `sync/prompts.ts` mirrors `entries.ts`: mirror-only reads, optimistic
mirror-write + `enqueue` + `engine.syncNow()`.

## Implementation Steps

### Step 1 — Prompt wire type + REST client
**Model:** sonnet — a typed mirror of `PromptOut` + two GET/POST calls, modelled on `entries.ts`.
Create `frontend/src/lib/api/prompts.ts`:
- `export interface Prompt { id; journal_id; source: 'reservoir'|'custom'|'followup';
  template_text; rendered_text; category: string|null; state:
  'pile'|'offered'|'answered'|'skipped'|'snoozed'; snooze_until: string|null; offered_at:
  string|null; position: number; about_entry_id: string|null; reservoir_prompt_id: string|null;
  created_at; updated_at; deleted_at: string|null; rev: number }` — mirror `PromptOut` exactly.
- `getToday(journalId): Promise<Prompt | null>` → `GET /journals/{id}/prompts/today`.
- `drawPrompt(journalId, shuffle=false): Promise<Prompt>` → `POST /journals/{id}/prompts/draw`.

### Step 2 — Dexie version(2): prompts store + MirrorPrompt
**Model:** opus — IndexedDB schema migration; a wrong index shape strands rows.
Edit `frontend/src/lib/sync/db.ts`:
- `export interface MirrorPrompt extends Prompt { is_deleted: 0 | 1 }` (IndexedDB can't index
  null/booleans — same reason as `MirrorEntry`).
- `prompts!: Table<MirrorPrompt, string>;` on `EvertoldDb`.
- Add `this.version(2).stores({ prompts: 'id, journal_id, state, is_deleted, offered_at,
  position' })` **after** the existing `version(1)` block (additive; no upgrade fn). Leave
  version(1) intact.
- `export function toMirrorPrompt(p: Prompt): MirrorPrompt` → `{ ...p, is_deleted: p.deleted_at
  === null ? 0 : 1 }`.
- `OutboxOp.entity: 'entry' | 'prompt'` (was `'entry'`). `OutboxAction` gains
  `'skip' | 'snooze' | 'reorder' | 'answer' | 'retire'`.

### Step 3 — Generalize the outbox by entity
**Model:** opus — coalescing/claim correctness is a never-lose-a-write invariant.
Edit `frontend/src/lib/sync/outbox.ts`:
- `EnqueueInput` gains `entity?: 'entry' | 'prompt'` (default `'entry'`).
- `enqueue` uses `input.entity ?? 'entry'` for the coalescing key
  `[entity+entity_id+action]` and when constructing the op (currently hardcodes `'entry'`).
- No change to `claim`/`ack`/`recordFailure` logic (they are entity-agnostic already), but
  verify the compound index `[entity+entity_id+action]` in `db.ts` version(1) still applies —
  it does; entity is now a real variable rather than a constant.

### Step 4 — applyPull handles prompts + putPrompt
**Model:** opus — atomic multi-store transaction; cursor + rows must move together.
Edit `frontend/src/lib/sync/mirror.ts`:
- `PullResponse` gains `prompts: Prompt[]` and `prompt_tombstones: { id; rev }[]` (rename the
  existing `tombstones` to `entry_tombstones` to match phase-4 Step 3, and update `api.ts`).
- `applyPull`: widen the transaction to include `db.prompts`; after the entry upsert/delete,
  `db.prompts.bulkPut(page.prompts.map(toMirrorPrompt))` and
  `db.prompts.bulkDelete(page.prompt_tombstones.map(t => t.id))`, all before the cursor `put`.
  Keep the "stale page dropped whole" guard.
- `export async function putPrompt(db, p: Prompt)` → `db.prompts.put(toMirrorPrompt(p))`.
- `listMirrorPrompts(db, journalId)` helpers: `pilePrompts` (state pile/snoozed, not deleted,
  custom-before-reservoir by position/created), `offeredPrompt` (newest offered not deleted).
- `wipeMirror`: also `db.prompts.clear()` inside its transaction.

### Step 5 — Engine writes back prompt acks
**Model:** sonnet — one symmetric branch beside the existing entry write-back.
Edit `frontend/src/lib/sync/engine.ts` `drainOutbox`: after `putEntry(db, result.entry)`, also
`if (result.prompt) await putPrompt(db, result.prompt)` (import `putPrompt`). And in
`drainPull`, nothing changes — `applyPull` owns prompts now.

### Step 6 — sync/prompts.ts read/write module
**Model:** opus — the offline write path for prompts; optimistic mirror + durable op.
Create `frontend/src/lib/sync/prompts.ts` (mirror the shape of `entries.ts`):
- Reads (mirror-only): `listPile(journalId)`, `getOffered(journalId)`, `getPrompt(id)`.
- Writes (optimistic mirror + `enqueue({entity:'prompt', ...})` + `engine.syncNow()`):
  - `skipPrompt(id)` → mirror `state=skipped`; op `skip`.
  - `snoozePrompt(id, untilIso)` → mirror `state=snoozed, snooze_until`; op `snooze`.
  - `composePrompt(journalId, text)` → mint `uuidv7()`, put a `MirrorPrompt`
    (`source:'custom', state:'pile', template_text=rendered_text=text, position: next`), op
    `create` with `payload:{journal_id, text}`.
  - `reorderPrompt(id, position)` → mirror `position`; op `reorder`.
  - `retirePrompt(id)` → mirror `is_deleted=1, deleted_at=now`; op `retire`.
  - Note: **answer** is not here — answering creates an entry carrying `answered_prompt_id`
    (phase 6 threads it through `createEntry`), and the server marks the prompt; the client
    optimistically sets the mirror prompt `state=answered` at that moment.

## Tests

Vitest, beside the existing sync unit tests (`engine.test.ts`, `entries.test.ts`,
`conflicts.test.ts`). Construct a fresh named `EvertoldDb` per test (the pattern those files
use).

| Test | Setup | Expected result |
|---|---|---|
| `applyPull upserts prompts` | page with 2 prompts | both in `db.prompts`; cursor advanced once |
| `applyPull drops prompt tombstones` | mirror has a prompt, page tombstones it | removed from `db.prompts` |
| `applyPull atomic with entries` | page with entries + prompts + cursor | all three stores + cursor reflect the page or none (stale page dropped) |
| `enqueue prompt entity keyed separately` | enqueue entry `skip`? no — enqueue prompt `skip` then entry `update` same id | two distinct ops; prompt op has `entity:'prompt'` |
| `composePrompt queues create` | `composePrompt(j, "Q?")` | mirror has a custom pile prompt; outbox has a `prompt/create` op with the same id |
| `skipPrompt optimistic + op` | offered mirror prompt, `skipPrompt` | mirror `state=skipped`; op enqueued |
| `wipeMirror clears prompts` | prompts present | `db.prompts.count()===0`, outbox untouched |
| `engine writes prompt ack` | push result with `prompt` | `putPrompt` reflected in mirror |

## Verification

```
cd frontend && npm run test:unit -- --run
cd frontend && npm run lint && npm run check
```
`npm run check` (svelte-check + tsc) must report 0 errors — the `Prompt`/`MirrorPrompt` types
and the `PullResponse` rename ripple through `api.ts` and the engine.
