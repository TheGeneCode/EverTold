# Plan: Reactions — Phase 4: Sync, client half

## Notes for future plans

- **`npm run check` came back with 0 errors after phase 3, not the type-error punch list this
  plan's Phase Context expects.** The hand-mirrored TS types in `frontend/src/lib/sync/mirror.ts`
  and `sync/api.ts` are not compile-coupled to the Python `SyncPullOut`/`SyncOpResult` schemas —
  nothing generates one from the other — so adding `reactions`/`reaction_tombstones`/`reaction`
  server-side produced no TS diagnostic pointing at the gap. Do not rely on `npm run check` to
  find every place this phase needs to touch; grep the wire-type definitions directly instead.
- **`op.entity_id` is a hint, not an identity, and the server now closes both ways that could
  go wrong** (`backend/src/evertold/sync/service.py::_apply_reaction_op`,
  `backend/src/evertold/reactions/service.py::set_reaction`): a `set` op whose `entity_id`
  collides with an *unrelated* existing reaction's id comes back `rejected` (not a 500), and
  two of the same person's devices racing to set an identical fresh triple are serialized by
  a `_reaction_lock` so both come back `applied` holding the *same* row rather than one
  raising `IntegrityError`. The client's ack-reconciliation path (this phase) can therefore
  assume `applied`/`duplicate`/`rejected` are the only outcomes a `set` op will ever produce —
  no need to special-case a 500 from this endpoint.

## Phase Context

Phase 4 of 7. Phase 3 made the server send reaction rows and accept reaction ops; the client
does not know they exist and `npm run check` is currently reporting the gap. This phase closes
it: a Dexie store, the apply pass, the outbox entity, the ack reconciliation, and
`sync/reactions.ts` — the one module every screen in phases 5 and 6 reads and writes through.

Still nothing visible. After this phase a reaction survives an offline boot and replays out of
airplane mode; phases 5 and 6 give it a screen.

Run after `entry-reactions-phase-03.md`. Strategy index:
`plans/entry-reactions/strategy-entry-reactions.md`. Sized for one `/implement-plan` session;
if a limit interrupts the run, just re-run `/implement-plan` — it resumes from its checkpoint.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Mirror row shape + "IndexedDB cannot index null" derived columns | `frontend/src/lib/sync/db.ts:14-30` |
| Additive Dexie versions, and why they need no upgrade function | `frontend/src/lib/sync/db.ts:114-129` |
| One-transaction apply and why atomicity is the whole point | `frontend/src/lib/sync/mirror.ts:34-75` |
| Single-row upsert on a push ack | `frontend/src/lib/sync/mirror.ts:81-93` (`putEntry`/`putPrompt`/`putFact`) |
| `wipeMirror`'s contract (and that it must not touch the outbox) | `frontend/src/lib/sync/mirror.ts:290-308` |
| The coalescing contract the one-verb design depends on | `frontend/src/lib/sync/outbox.ts:43-106` (`enqueue`) |
| Ack write-back loop | `frontend/src/lib/sync/engine.ts:105-114` |
| Optimistic-write-then-enqueue-then-syncNow | `frontend/src/lib/sync/prompts.ts:140` (`askQuestion`) |
| Wire types | `frontend/src/lib/api/reactions.ts` (phase 2), `frontend/src/lib/sync/api.ts` |
| Existing unit-test harness for the mirror | `frontend/src/lib/sync/test-helpers.ts`, `frontend/src/lib/sync/*.test.ts` |

## Approach

The mirror gains a `reactions` store as an additive `version(6)` — no upgrade function, earlier
versions untouched, exactly as versions 2–4 were added. Its compound index
`[entry_id+person_id+emoji]` is the one that matters: it is how `toggleReaction` finds the row
this person already holds for a triple, which is what keeps the local row id stable across
toggles — and a stable `entity_id` is what makes the outbox's coalescing land on one row instead
of a queue of alternating intents.

`toggleReaction` is the only write door. It reads the local row for the triple, flips it
(mint → live, live → tombstoned, tombstoned → live, always reusing the id), writes the mirror
optimistically, then enqueues one `set` op carrying the resulting desired state. Because every
toggle for a triple reuses one `entity_id` and one action, `enqueue` coalesces them and the last
tap wins — which is the correct answer and, per `enqueue`'s own docstring, the only safe one.

The ack handler needs one thing the other entities do not: the server may answer with a row
carrying a **different id** than the one pushed (another device minted the triple first). The
engine writes the authoritative row and drops the local guess when the ids differ, in that
order, so a reader between the two writes sees one row rather than none.

A `clear` that had nothing to clear comes back `applied` with `reaction: null`. The engine must
not treat null as "nothing to do and no local change" — the local row is already tombstoned by
the optimistic write, which is the correct end state, so null is genuinely a no-op here. Say so
in a comment; it is the kind of null a later reader will otherwise "fix".

## Implementation Steps

### Step 1 — The mirror store

**Model:** opus — a Dexie schema version is a migration on the elder's device; getting the
version number or the index wrong is a corrupted mirror on real hardware, and `is_deleted` is
the documented "IndexedDB cannot index null" trap.

Modify `frontend/src/lib/sync/db.ts`:

1. Import `type Reaction` from `$lib/api/reactions`.

2. Add the mirror interface beside `MirrorFact`:

```ts
/**
 * A mirrored reaction: the wire shape plus the indexable `is_deleted` twin, same reasoning as
 * `MirrorEntry`. The wire row's `label` ("a heart") is mirrored as-is — it is what the
 * Journaler's sentence is built from, and it has to be right with no signal.
 */
export interface MirrorReaction extends Reaction {
	is_deleted: 0 | 1;
}
```

3. Extend `OutboxAction` with `| 'set'`.

4. Extend `OutboxOp.entity` to `'entry' | 'prompt' | 'fact' | 'reaction'`.

5. Declare `reactions!: Table<MirrorReaction, string>;` on `EvertoldDb` and add:

```ts
		// Additive store, same reasoning as versions 2-4: no upgrade function, earlier versions
		// left untouched. The compound `[entry_id+person_id+emoji]` index is load-bearing rather
		// than an optimisation — it is how `toggleReaction` finds the row this person already
		// holds for a triple, and reusing that row's id across toggles is what lets the outbox
		// coalesce a tap-untap-tap into one op instead of a queue of alternating intents.
		this.version(6).stores({
			reactions: 'id, entry_id, person_id, is_deleted, [entry_id+person_id+emoji]'
		});
```

6. Add the converter beside the other three:

```ts
/** Wire row -> mirror row, same reasoning as `toMirrorEntry`. */
export function toMirrorReaction(reaction: Reaction): MirrorReaction {
	return {
		...reaction,
		is_deleted: reaction.deleted_at === null ? 0 : 1
	};
}
```

### Step 2 — Apply, upsert, read, wipe

**Model:** opus — `applyPull`'s atomicity is the guard against a silently missing row, and
widening its transaction is the edit most likely to break it quietly.

Modify `frontend/src/lib/sync/mirror.ts`:

1. `PullResponse` gains `reactions: Reaction[]` and `reaction_tombstones: { id: string; rev: number }[]`.

2. `applyPull` — add `db.reactions` to the `db.transaction('rw', ...)` argument list (it must be
   inside the *same* transaction as the cursor write; a reaction applied outside it could be
   lost while the cursor moved past it) and add the bulkPut/bulkDelete pair after the facts,
   following the existing `if (…length > 0)` shape.

3. Add the single-row upsert and a deleter:

```ts
/** Upsert a single reaction row the server just confirmed. Same contract as `putEntry`. */
export async function putReaction(db: EvertoldDb, reaction: Reaction): Promise<void> {
	await db.reactions.put(toMirrorReaction(reaction));
}

/**
 * Drop one locally-minted reaction row by id.
 *
 * Used only by the ack path, and only when the server answered with a *different* id for the
 * same (entry, person, emoji) triple — another of this person's devices got there first. The
 * authoritative row is written before this runs, so a reader in between sees one row, never
 * none.
 */
export async function dropReaction(db: EvertoldDb, reactionId: string): Promise<void> {
	await db.reactions.delete(reactionId);
}
```

4. Add the two reads the later phases need:

```ts
/** Live reactions on one memory, oldest first — the order the server's `list_for_entry` uses. */
export async function entryReactions(
	db: EvertoldDb,
	entryId: string
): Promise<MirrorReaction[]> {
	const rows = await db.reactions.where('entry_id').equals(entryId).toArray();
	return rows
		.filter((row) => row.is_deleted === 0)
		.sort((a, b) =>
			a.created_at === b.created_at
				? a.id.localeCompare(b.id)
				: a.created_at.localeCompare(b.created_at)
		);
}

/**
 * This person's row for one triple, tombstoned or not.
 *
 * Deliberately returns a tombstoned row too: re-reacting must reuse that row's id, both so the
 * server's UNIQUE index sees a restore rather than a second insert and so the outbox keeps
 * coalescing onto one op.
 */
export function reactionFor(
	db: EvertoldDb,
	entryId: string,
	personId: string,
	emoji: string
): Promise<MirrorReaction | undefined> {
	return db.reactions.where('[entry_id+person_id+emoji]').equals([entryId, personId, emoji]).first();
}

/**
 * Every live reaction the mirror holds, newest first — what the Journaler's Home reads.
 * Deciding *whose* reactions belong on a screen is the caller's job, not this one's.
 */
export async function listAllMirrorReactions(db: EvertoldDb): Promise<MirrorReaction[]> {
	const rows = await db.reactions.toArray();
	return rows
		.filter((row) => row.is_deleted === 0)
		.sort((a, b) =>
			a.created_at === b.created_at
				? b.id.localeCompare(a.id)
				: b.created_at.localeCompare(a.created_at)
		);
}
```

5. `wipeMirror` — add `db.reactions` to its transaction and `await db.reactions.clear();` beside
   the others. Its docstring's rule is unchanged and still true: the outbox is left alone.

### Step 3 — Outbox and engine

**Model:** opus — the ack path decides what the mirror ends up holding, and the differing-id
case has no precedent in this file to copy.

1. `frontend/src/lib/sync/outbox.ts` — `EnqueueInput.entity` becomes
   `'entry' | 'prompt' | 'fact' | 'reaction'`. Nothing else in the module changes; the
   coalescing rules already do the right thing for a single-verb entity, which is why it is a
   single verb.

2. `frontend/src/lib/sync/api.ts` — extend whatever local type mirrors `SyncOpResult` with
   `reaction: Reaction | null`, and `PullResponse`'s two new lists if that module re-declares
   them.

3. `frontend/src/lib/sync/engine.ts` — import `dropReaction, putReaction` and extend the ack
   loop:

```ts
				// A reaction is keyed on (entry, person, emoji) under a UNIQUE index, so the
				// server may answer with a row this person minted on another device — a
				// different id for the same intent. Write the authoritative row first, then
				// drop the local guess: a reader between the two sees one row, never none.
				// `result.reaction === null` is a real "applied" outcome (a clear with nothing
				// to clear); the optimistic local tombstone is already the right end state, so
				// there is nothing to do. Do not "fix" this into an error branch.
				if (result.reaction !== null) {
					await putReaction(db, result.reaction);
					if (result.reaction.id !== op.entity_id) await dropReaction(db, op.entity_id);
				}
```

The loop currently iterates `results` alone; it needs the matching op to know `entity_id`.
Pair them the way `api/sync.py` does (`zip(payload.ops, outcomes, strict=True)` server-side) —
build a `Map` from `op_id` to op out of `batch` before the loop rather than assuming index
alignment, because `ack` has already run by then and nothing guarantees ordering downstream.

### Step 4 — The write door

**Model:** sonnet — a new module modelled closely on `sync/prompts.ts::askQuestion`, with the
whole desired-state rule spelled out below.

Create `frontend/src/lib/sync/reactions.ts`:

```ts
import { db, type MirrorReaction } from '$lib/sync/db';
import { engine } from '$lib/sync/engine';
import { uuidv7 } from '$lib/sync/ids';
import {
	entryReactions,
	listAllMirrorReactions,
	putReaction,
	reactionFor
} from '$lib/sync/mirror';
import { enqueue } from '$lib/sync/outbox';

/**
 * Every reaction read and write goes through here — the reaction sibling of `entries.ts` and
 * `prompts.ts`. Reads are mirror-only; the one write applies optimistically then queues a
 * single `set` op carrying the *desired state*.
 *
 * One verb, not two, and one stable row id per (entry, person, emoji) triple. Together those
 * make `enqueue`'s coalescing correct: a tap-untap-tap collapses into one op whose payload is
 * the last intent, instead of a queue of alternating ops whose relative order would decide the
 * outcome.
 */
export function listEntryReactions(entryId: string): Promise<MirrorReaction[]> {
	return entryReactions(db, entryId);
}

export function listAllReactions(): Promise<MirrorReaction[]> {
	return listAllMirrorReactions(db);
}

/** The live emoji this person has left on one memory — what the bar renders as pressed. */
export async function myEmoji(entryId: string, personId: string): Promise<string[]> {
	const rows = await entryReactions(db, entryId);
	return rows.filter((row) => row.person_id === personId).map((row) => row.emoji);
}

/**
 * Leave this emoji, or take it back if it is already there. Returns the row's new state.
 *
 * The id is reused across toggles — minted once, then found again through the compound index —
 * because the server's UNIQUE index makes re-reacting a *restore* of that same row, and because
 * a stable id is what the outbox coalesces on.
 *
 * `person_display_name` and `label` are left null on the optimistic row: this device cannot
 * name an arbitrary emoji and should not guess at the reactor's own display name. The push ack
 * fills both in, and the only screen that renders them (the Journaler's) is not this device.
 */
export async function toggleReaction(
	entryId: string,
	personId: string,
	emoji: string
): Promise<MirrorReaction> {
	const nowIso = new Date().toISOString();
	const existing = await reactionFor(db, entryId, personId, emoji);
	const on = existing === undefined || existing.is_deleted === 1;

	const updated: MirrorReaction =
		existing === undefined
			? {
					id: uuidv7(),
					entry_id: entryId,
					person_id: personId,
					person_display_name: null,
					emoji,
					label: null,
					rev: 0,
					created_at: nowIso,
					updated_at: nowIso,
					deleted_at: null,
					is_deleted: 0
				}
			: {
					...existing,
					updated_at: nowIso,
					deleted_at: on ? null : nowIso,
					is_deleted: on ? 0 : 1
				};

	await putReaction(db, updated);
	await enqueue(db, {
		entity: 'reaction',
		entity_id: updated.id,
		action: 'set',
		payload: { entry_id: entryId, emoji, on }
	});
	void engine.syncNow();
	return updated;
}
```

### Step 5 — Tests

**Model:** haiku — vitest bodies transcribed from the table, against the existing
`test-helpers.ts` fake-db harness.

Create `frontend/src/lib/sync/reactions.test.ts` and extend
`frontend/src/lib/sync/mirror.test.ts` (or whichever module currently covers `applyPull`) with
the pull cases. Add `makeReaction` to `frontend/src/lib/sync/test-helpers.ts` beside
`makePrompt`.

## Tests

Harness: `frontend/src/lib/sync/test-helpers.ts` (each test constructs its own named
`EvertoldDb`).

| Test name | Setup | Expected result |
|---|---|---|
| `applyPull stores reactions` | A page with one reaction | Row in `db.reactions` with `is_deleted: 0` |
| `applyPull drops tombstoned reactions` | Page 1 stores it, page 2 tombstones its id | Row gone |
| `applyPull is atomic across four stores` | A page whose reaction write is made to throw | Cursor is unchanged — nothing half-applied |
| `applyPull ignores a stale page` | `new_cursor` behind the stored one, carrying a reaction tombstone | Existing live row survives |
| `wipeMirror clears reactions and keeps the outbox` | One reaction, one queued op | `reactions` empty, outbox intact |
| `entryReactions returns live rows oldest first` | Three rows, one tombstoned | Two rows, `created_at` then `id` ascending |
| `reactionFor finds a tombstoned row` | One tombstoned row for the triple | Returns it |
| `toggleReaction mints a live row and queues on:true` | Empty mirror | Row `is_deleted: 0`; one outbox op `{entity:'reaction', action:'set', payload:{on:true}}` |
| `toggleReaction twice returns to not-reacted` | Toggle, toggle | Row `is_deleted: 1`; **one** outbox op, payload `on:false` |
| `toggleReaction three times coalesces to on` | Toggle ×3 | Row live; one outbox op, `on:true` |
| `toggleReaction reuses the row id across toggles` | Toggle ×4 | Same `id` throughout |
| `toggleReaction keeps distinct emoji apart` | ❤️ then 🫂 | Two live rows, two outbox ops, different `entity_id` |
| `toggleReaction does not coalesce across entries` | Same emoji on two entries | Two ops |
| `myEmoji lists only this person's live emoji` | Rows from two people, one tombstoned | Only this person's live ones |
| `engine writes the acked reaction row` | Push result `reaction` with the pushed id | Mirror row matches the server's `label` and `rev` |
| `engine reconciles a differing server id` | Result `reaction.id` differs from `op.entity_id` | Server row present, local guess gone, exactly one row for the triple |
| `engine tolerates a null reaction result` | Result `applied` with `reaction: null` | Local tombstone untouched, no throw |
| existing `applyPull` / `engine` / `outbox` suites | — | All still pass |

## Verification

```powershell
cd frontend; npm run lint; npm run check; npm run test:unit
cd frontend; npx playwright test e2e/offline.spec.ts
cd backend; uv run pytest -k sync -q
```

`e2e/offline.spec.ts` is in the list because `version(6)` runs on a real IndexedDB there; a bad
schema version shows up as a failed upgrade, not as a type error.
