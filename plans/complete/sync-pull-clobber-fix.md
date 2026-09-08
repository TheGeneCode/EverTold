# Plan: Guard applyPull against unacked local writes (BACKLOG.md #18)

## Context

`applyPull` (`frontend/src/lib/sync/mirror.ts:57-86`) bulk-writes each mirror table directly
from a pull page, with no awareness of the outbox. A pull that lands between a local write and
its push ack overwrites the newer local state with the server's pre-push snapshot — observed as
a custom-audience share reverting to private, and, for prompts, an offline-drawn question
vanishing because its tombstone gets applied over an un-acked local `putPrompt`. This is a P0
safety-invariant violation (CLAUDE.md: "a local unsynced draft must never be silently lost").
The fix parks a pulled row/tombstone instead of applying it when its id has a pending local
outbox op, and promotes the parked value into the mirror once that op settles.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Pull application, cursor/atomicity invariant | `frontend/src/lib/sync/mirror.ts::applyPull` |
| Mirror schema, Dexie version chain | `frontend/src/lib/sync/db.ts::EvertoldDb` |
| Outbox queue, `ack`/`isPending` precedent | `frontend/src/lib/sync/outbox.ts` |
| Push→ack→pull orchestration | `frontend/src/lib/sync/engine.ts::drainOutbox`, `drainPull` |
| Sync-layer test fixtures | `frontend/src/lib/sync/test-helpers.ts` (`freshDb`, `makeEntry`, `makePrompt`, `makeFact`, `makeReaction`) |
| Existing `applyPull` test conventions | `frontend/src/lib/sync/mirror.test.ts` (`page()` helper, per-entity `describe` blocks) |
| Existing outbox test conventions | `frontend/src/lib/sync/outbox.test.ts` |
| Engine test conventions (mocked `syncPull`/`syncPush`) | `frontend/src/lib/sync/engine.test.ts` |

## Approach

Add one additive Dexie table, `deferredPulls`, keyed `${entity}:${entity_id}`, holding at most
one parked row per id: the wire row for a parked `put`, or nothing (just the id) for a parked
tombstone. `applyPull` partitions each entity's incoming rows/tombstones by whether the id has
any queued outbox op (`pendingEntityIds`, batched); non-pending ids apply exactly as today,
pending ids get parked. `flushDeferredPulls` promotes a batch of ids' parked rows into the live
mirror once queried fresh and found no-longer-pending — called from `engine.ts`'s `drainOutbox`
right after `ack()`, which already covers every terminal outbox outcome (applied, duplicate,
conflict, rejected). This keeps the fix in the sync layer only: `entries.ts`, `prompts.ts`,
`facts.ts` and `reactions.ts` need no changes, because none of them write past `applyPull`.

Rejected: guarding at read time (e.g. `getMirrorEntry` prefers the outbox's optimistic view)
instead of at write time — this would need every one of ~20 mirror read functions to know about
the outbox, whereas parking the write is one code path. Rejected: dropping the pulled row
outright instead of parking it — the cursor still advances past it, so a permanently-dropped row
whose local op ends in `rejected` would leave the mirror silently stale with nothing to correct
it; parking makes the row recoverable the moment the local op resolves.

## Implementation Steps

**Model profile:** 1 opus · 4 sonnet

### Step 1 — Add the `deferredPulls` table
**Model:** sonnet — additive schema change following the version(2)-(4) precedent already in the file.

`frontend/src/lib/sync/db.ts`:

1. After the `MirrorReaction` interface (line 52), add:

```ts
/**
 * A pulled row or tombstone parked instead of applied, because `entity_id` had an unacked
 * local outbox op when the page arrived — applying it would have overwritten that write with
 * stale server state (docs/BACKLOG.md #18). `mirror.ts::flushDeferredPulls` promotes it into
 * the live mirror once the local op settles and no fresher local write has taken its place.
 */
export interface DeferredPull {
	/** `${entity}:${entity_id}` — ids are not namespaced across the four mirror tables. */
	key: string;
	entity: 'entry' | 'prompt' | 'fact' | 'reaction';
	entity_id: string;
	kind: 'put' | 'tombstone';
	/** The wire row this pull carried. Present only when `kind` is `'put'`. */
	row?: Entry | Prompt | LifeFact | Reaction;
}
```

2. In `EvertoldDb`, add the table property alongside the others (after `reactions!: Table<MirrorReaction, string>;` at line 126):

```ts
	deferredPulls!: Table<DeferredPull, string>;
```

3. After `this.version(7).stores({...})` (closes at line 187), add:

```ts
		// Additive store, same reasoning as version(2)-(4): no upgrade function needed, earlier
		// versions untouched. `entity_id` is indexed (not unique) so `flushDeferredPulls` can
		// look up every parked row for a batch of just-acked ids in one query.
		this.version(8).stores({
			deferredPulls: 'key, entity_id'
		});
```

### Step 2 — Batch pending-id lookup in the outbox
**Model:** sonnet — one small pure query function, parallel to the existing `isPending`.

`frontend/src/lib/sync/outbox.ts`: after `isPending` (ends line 181), add:

```ts

/**
 * Which of these ids currently have any queued op (claimed or not) — `isPending` batched for
 * `applyPull`'s per-page partition and `flushDeferredPulls`'s settle check. A claimed row still
 * counts: its push is in flight, and a pulled row landing before that response settles is
 * exactly the race this guards against.
 */
export async function pendingEntityIds(db: EvertoldDb, entityIds: string[]): Promise<Set<string>> {
	if (entityIds.length === 0) return new Set();
	const rows = await db.outbox.where('entity_id').anyOf(entityIds).toArray();
	return new Set(rows.map((row) => row.entity_id));
}
```

### Step 3 — Park-and-flush in `mirror.ts`
**Model:** opus — cross-cutting flush/dedupe ordering across four entity tables, interacting
with the existing cursor-atomicity invariant; must not regress any of the ~15 existing
`applyPull` tests in `mirror.test.ts`. This step stands alone: only this file changes.

`frontend/src/lib/sync/mirror.ts`:

1. Update the import block (lines 1-19) to add:

```ts
import type { Table } from 'dexie';
```
placed as the first import line (Dexie type import, alphabetically before the `$lib/api/*`
imports already there). Add `type DeferredPull,` to the `$lib/sync/db` import list (after
`type EvertoldDb,` at line 8). Add a new import:

```ts
import { pendingEntityIds } from '$lib/sync/outbox';
```

2. Replace `applyPull` (current lines 57-86) with:

```ts
export async function applyPull(db: EvertoldDb, page: PullResponse): Promise<void> {
	await db.transaction(
		'rw',
		db.entries,
		db.prompts,
		db.facts,
		db.reactions,
		db.deferredPulls,
		db.outbox,
		db.meta,
		async () => {
			if (page.new_cursor < (await readCursor(db))) return;
			await applyEntityPage(
				db,
				'entry',
				db.entries,
				page.entries,
				page.entry_tombstones,
				toMirrorEntry
			);
			await applyEntityPage(
				db,
				'prompt',
				db.prompts,
				page.prompts,
				page.prompt_tombstones,
				toMirrorPrompt
			);
			await applyEntityPage(db, 'fact', db.facts, page.facts, page.fact_tombstones, toMirrorFact);
			await applyEntityPage(
				db,
				'reaction',
				db.reactions,
				page.reactions,
				page.reaction_tombstones,
				toMirrorReaction
			);
			await db.meta.put({ key: CURSOR_KEY, value: page.new_cursor });
		}
	);
}

function deferredKey(entity: DeferredPull['entity'], entityId: string): string {
	return `${entity}:${entityId}`;
}

/**
 * Apply one entity's rows and tombstones, parking anything whose id has a pending local
 * outbox op instead of overwriting it. A put is applied (or parked) before a tombstone for
 * the same id within this function, so an id appearing in both this page's rows and its
 * tombstones still resolves tombstone-wins, exactly as `applyPull` did before this helper
 * existed.
 */
async function applyEntityPage<Wire extends { id: string }, Mirror extends { id: string }>(
	db: EvertoldDb,
	entity: DeferredPull['entity'],
	table: Table<Mirror, string>,
	rows: Wire[],
	tombstones: { id: string; rev: number }[],
	toMirror: (row: Wire) => Mirror
): Promise<void> {
	if (rows.length === 0 && tombstones.length === 0) return;

	const deleteIds = tombstones.map((stone) => stone.id);
	// A row with no id (only reachable via a malformed test fixture) must still reach
	// `bulkPut` and throw there, exactly as it did before this function existed -- never
	// silently treated as "not pending" and dropped from the page.
	const idsToCheck = [...new Set([...rows.map((row) => row.id), ...deleteIds])].filter(
		(id): id is string => typeof id === 'string'
	);
	const pending = await pendingEntityIds(db, idsToCheck);

	const putsToApply = rows.filter((row) => !pending.has(row.id));
	const putsToDefer = rows.filter((row) => pending.has(row.id));
	const deletesToApply = deleteIds.filter((id) => !pending.has(id));
	const deletesToDefer = deleteIds.filter((id) => pending.has(id));

	if (putsToApply.length > 0) await table.bulkPut(putsToApply.map(toMirror));
	if (deletesToApply.length > 0) await table.bulkDelete(deletesToApply);

	// Either branch just gave these ids a definitive mirror state, superseding anything
	// parked for them from an earlier page.
	const settledIds = [...putsToApply.map((row) => row.id), ...deletesToApply];
	if (settledIds.length > 0) {
		await db.deferredPulls.bulkDelete(settledIds.map((id) => deferredKey(entity, id)));
	}

	if (putsToDefer.length > 0) {
		await db.deferredPulls.bulkPut(
			putsToDefer.map((row) => ({
				key: deferredKey(entity, row.id),
				entity,
				entity_id: row.id,
				kind: 'put' as const,
				row
			}))
		);
	}
	if (deletesToDefer.length > 0) {
		await db.deferredPulls.bulkPut(
			deletesToDefer.map((id) => ({
				key: deferredKey(entity, id),
				entity,
				entity_id: id,
				kind: 'tombstone' as const
			}))
		);
	}
}

/**
 * Promote a batch of just-settled ids' parked pulls into the live mirror. Called once per
 * `ack()` batch in `engine.ts`'s `drainOutbox`, covering every terminal outcome `ack` already
 * covers (applied, duplicate, conflict, rejected): whichever local op made an id ineligible
 * during a prior `applyPull` is resolved now, so a page that arrived in the meantime -- parked
 * rather than dropped -- is safe to apply, unless a fresher local write (coalesced in after the
 * claim, or enqueued after the ack) has already taken its place.
 */
export async function flushDeferredPulls(db: EvertoldDb, entityIds: string[]): Promise<void> {
	if (entityIds.length === 0) return;
	await db.transaction(
		'rw',
		db.entries,
		db.prompts,
		db.facts,
		db.reactions,
		db.deferredPulls,
		db.outbox,
		async () => {
			const deferred = await db.deferredPulls.where('entity_id').anyOf(entityIds).toArray();
			if (deferred.length === 0) return;
			const stillPending = await pendingEntityIds(
				db,
				deferred.map((row) => row.entity_id)
			);
			for (const row of deferred) {
				if (stillPending.has(row.entity_id)) continue;
				await applyDeferredRow(db, row);
				await db.deferredPulls.delete(row.key);
			}
		}
	);
}

async function applyDeferredRow(db: EvertoldDb, deferred: DeferredPull): Promise<void> {
	switch (deferred.entity) {
		case 'entry':
			if (deferred.kind === 'put') await db.entries.put(toMirrorEntry(deferred.row as Entry));
			else await db.entries.delete(deferred.entity_id);
			return;
		case 'prompt':
			if (deferred.kind === 'put') await db.prompts.put(toMirrorPrompt(deferred.row as Prompt));
			else await db.prompts.delete(deferred.entity_id);
			return;
		case 'fact':
			if (deferred.kind === 'put') await db.facts.put(toMirrorFact(deferred.row as LifeFact));
			else await db.facts.delete(deferred.entity_id);
			return;
		case 'reaction':
			if (deferred.kind === 'put')
				await db.reactions.put(toMirrorReaction(deferred.row as Reaction));
			else await db.reactions.delete(deferred.entity_id);
			return;
	}
}
```

Leave every other exported function in `mirror.ts` untouched.

### Step 4 — Wire the flush into the engine's push cycle
**Model:** sonnet — five-line, fully specified given Step 3's exported signature.

`frontend/src/lib/sync/engine.ts`:

1. Add `flushDeferredPulls` to the existing `$lib/sync/mirror` import (line 4-12), e.g.:

```ts
import {
	applyPull,
	dropReaction,
	flushDeferredPulls,
	putEntry,
	putFact,
	putPrompt,
	putReaction,
	readCursor
} from '$lib/sync/mirror';
```

2. In `drainOutbox` (lines 96-148), immediately after the existing `ack(...)` call (lines
   106-109), insert:

```ts
			await flushDeferredPulls(
				db,
				batch.map((op) => op.entity_id)
			);
```

so the block reads (unchanged lines shown for placement only):

```ts
				const { results } = await syncPush(batch);
				await ack(
					db,
					results.map((result) => result.op_id)
				);
				await flushDeferredPulls(
					db,
					batch.map((op) => op.entity_id)
				);
				outstanding = [];
				acked = acked || results.length > 0;
```

Nothing else in `engine.ts` changes.

### Step 5 — Tests
**Model:** sonnet — mechanical given the exact scenarios and helpers named below.

Add to `frontend/src/lib/sync/mirror.test.ts` (new `describe` block after the existing
`applyPull` block, i.e. after line 342; import `enqueue` and `ack` from `$lib/sync/outbox` at
the top alongside the existing `enqueue, pendingCount` import):

- `describe('applyPull with a pending local write', ...)` containing the six cases in the
  Tests table below.

Add to `frontend/src/lib/sync/outbox.test.ts` (new `describe('pendingEntityIds', ...)` block,
import `pendingEntityIds` alongside the existing named imports from `$lib/sync/outbox`):
the one case below.

Add one case to `frontend/src/lib/sync/db.test.ts`, in a new `describe('EvertoldDb version(8)
deferredPulls', ...)` block (no upgrade function to test, just that the store exists and is
queryable — same reasoning as the existing version(7) compound-index test at line 130).

## Tests

| Test | Setup | Expected |
|---|---|---|
| `applyPull parks a pulled update for an id with an unacked local write` | `enqueue(db, { entity_id: 'a', action: 'update', payload: {} })`; then `applyPull(db, page({ entries: [makeEntry({ id: 'a', body: 'stale server body' })], new_cursor: 1 }))` on a mirror that already has `putEntry`'d a local row `{ id: 'a', body: 'fresh local body' }` (write it via `db.entries.put(toMirrorEntry(makeEntry({ id: 'a', body: 'fresh local body' })))` before the pull) | `(await db.entries.get('a'))?.body` is still `'fresh local body'`; `readCursor(db)` is `1` (cursor still advances); `(await db.deferredPulls.get('entry:a'))?.row` matches the pulled (stale) row |
| `applyPull parks a pulled tombstone for an id with an unacked local write` | Same local write + enqueue as above; `applyPull(db, page({ entry_tombstones: [{ id: 'a', rev: 1 }], new_cursor: 1 }))` | `db.entries.get('a')` still returns the local row; `db.deferredPulls.get('entry:a')` has `kind: 'tombstone'` |
| `applyPull still applies a pulled row for an id with no pending op` | No `enqueue`; `applyPull(db, page({ entries: [makeEntry({ id: 'a' })], new_cursor: 1 }))` | `db.entries.get('a')` is defined; `db.deferredPulls.count()` is `0` |
| `applyPull resolves same-page tombstone-wins even when the id is deferred` | `enqueue` for id `'a'`; `applyPull(db, page({ entries: [makeEntry({ id: 'a' })], entry_tombstones: [{ id: 'a', rev: 1 }], new_cursor: 1 }))` | `db.deferredPulls.get('entry:a')` has `kind: 'tombstone'` (not `'put'`) |
| `applyPull parks the sibling prompt shape from the item-18 repro trace` | `enqueue(db, { entity: 'prompt', entity_id: 'p1', action: 'skip', payload: {} })`; local mirror already has `putPrompt`'d `makePrompt({ id: 'p1', state: 'offered' })`; `applyPull(db, page({ prompt_tombstones: [{ id: 'p1', rev: 1 }], new_cursor: 1 }))` | `db.prompts.get('p1')` still returns the offered row |
| `flushDeferredPulls promotes a parked put once its local op is acked` | `enqueue` + `db.entries.put(toMirrorEntry(makeEntry({ id: 'a', body: 'local' })))`; `applyPull(db, page({ entries: [makeEntry({ id: 'a', body: 'server' })], new_cursor: 1 }))` (parks it); then `ack(db, [the enqueued op_id])` followed by `flushDeferredPulls(db, ['a'])` | `(await db.entries.get('a'))?.body` is now `'server'`; `db.deferredPulls.get('entry:a')` is `undefined` |
| `flushDeferredPulls leaves a row parked when a fresh local write coalesced in after the ack` | Same as above through the first `ack`, but enqueue a *second* op for id `'a'` before calling `flushDeferredPulls` | `db.entries.get('a')` is unchanged (still parked); `db.deferredPulls.get('entry:a')` still present |
| `pendingEntityIds returns only ids with a queued op, including claimed ones` | `enqueue` for `'a'`; `claim(db)` it (still counts); nothing queued for `'b'` | `pendingEntityIds(db, ['a', 'b'])` equals `new Set(['a'])` |
| `EvertoldDb version(8) opens with a queryable deferredPulls store` | `new EvertoldDb(name)`, `.open()`, `db.deferredPulls.put({ key: 'entry:x', entity: 'entry', entity_id: 'x', kind: 'tombstone' })` | `db.verno` is `8`; `db.deferredPulls.where('entity_id').equals('x').first()` resolves the row |

## Verification

```
just check-fast
```
(lint at 0 warnings + unit tests, both stacks — no e2e needed; this change has no
`scripts/`/`ops/`/`docker-compose*.yml`/deploy-config surface and touches no shared layout,
so neither `just test-api-ops` nor `just test-matrix-fast` applies.)
