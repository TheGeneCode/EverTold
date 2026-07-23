# Plan: Offline PWA & Sync — Phase 2: Dexie mirror + outbox

## Notes for future plans (from phase 1 as built)

- **`_apply_one` guards writes with `service.get_writable_entry`, not `get_entry`.** A Viewer
  who can *read* an entry cannot provoke a conflict copy with a stale `base_rev` — that op
  comes back `rejected`. The client must not treat "I can see it" as "I may queue an op on it".
- **Every `duplicate` result is visibility-filtered.** `result.entry` is `null` when the row
  is not readable by the caller, so the mirror must tolerate a `duplicate` with no entry
  rather than assuming one is always present.
- **Ops are applied sequentially, each in its own transaction, in the order sent.** Two
  `update` ops on the same entity in one batch therefore settle in order, and the second one
  sees the rev the first produced — so a second op still carrying the *original* `base_rev`
  conflicts with its own sibling. The outbox's per-`(entity, entity_id, action)` coalescing
  is what prevents this; it is a correctness requirement, not just a size optimisation.
- **A payload value the server cannot read is `rejected`, never a 500.** ISO date strings are
  converted server-side (`"1962-04-01"` → `date`); an explicit `null` on `body` or
  `occurred_precision` is refused, as is a non-list `audience_ids`/`person_ids`. Send dates as
  ISO strings and simply omit a field you do not mean to change.
- **`rejected` ops are ledgered.** Re-pushing one under the same `op_id` returns `duplicate`,
  not a second `rejected`. The client drops a `rejected` op and never retries it.
- **A tombstone can name a conflict copy's id** (it lives in a journal the viewer can reach)
  but never its content. Tombstone means "drop this id" — do not infer deletion from it.
- **`new_cursor` never advances past a row cut off by `limit`.** Keep pulling while
  `has_more` is true; an exhausted cursor comes back unchanged with both lists empty.

## Phase Context

Phase 2 of 5. Phase 1 shipped `POST /api/sync/pull` and `POST /api/sync/push` with the
`sync_op` ledger and conflict copies, so the server contract is fixed and testable.

This phase builds the client's durable data layer — client-side UUIDv7, the Dexie schema, the
mirror (apply a pull, read entries, wipe), and the coalescing outbox — all as pure modules with
heavy Vitest coverage. **Nothing in the UI changes in this phase**; the app stays exactly as it
behaves today, which is what keeps this phase safe to land on its own.

Run this after `offline-pwa-sync-phase-01.md` is complete and all its tests pass.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

See `strategy-offline-pwa-sync.md` for stack decisions and the architecture tree.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Entry wire type (already carries `rev`, `conflict_of_entry_id`) | `import type { Entry, EntryDraft, Visibility } from '$lib/api/entries'` |
| Server id format to stay compatible with | [backend/src/evertold/models/base.py](backend/src/evertold/models/base.py) `new_id` — UUIDv7 via `uuid6.uuid7()` |
| Storage-throws guard pattern | [frontend/src/lib/journaler/storage.ts](frontend/src/lib/journaler/storage.ts) `safeStorage()` |
| Vitest config (one `server`/node project today) | [frontend/vite.config.ts](frontend/vite.config.ts) `test.projects` |
| Test style to match | [frontend/src/lib/journaler/autosave.test.ts](frontend/src/lib/journaler/autosave.test.ts) |
| Phase-1 wire shapes | `SyncPullOut`, `SyncOpIn`, `SyncOpResult` in [backend/src/evertold/api/schemas.py](backend/src/evertold/api/schemas.py) |

## Approach

Dexie holds three tables: `entries` (the mirror), `outbox` (pending ops), and `meta` (cursor
and, in phase 3, last-known auth). IndexedDB cannot index `null` or booleans, so the mirror
row carries a derived `is_deleted: 0 | 1` alongside the wire `deleted_at` string — indexing on
`deleted_at` directly would silently drop every live entry from the index.

The outbox coalesces on `(entity, entity_id, action)`: a second `entry.update` for the same
entry replaces the queued payload and **keeps the original `base_rev`**, because that rev is
what the client actually last saw from the server. Bumping it on each keystroke would make the
conflict check meaningless. Ops still carry a monotonic `seq` so cross-action order
(update → publish) survives.

`applyPull` and `enqueue` each run inside a single Dexie transaction. Half-applied state is
the one failure mode a disposable mirror cannot recover from silently: the cursor must never
advance past rows that did not land.

Rejected alternative: storing the outbox in localStorage next to the phase-4 `draftCache`.
Bodies are unbounded, localStorage is synchronous and quota-fragile, and the whole point of
this phase is that a long offline writing session is durable.

## Implementation Steps

### Step 1 — Dependencies and the Vitest IndexedDB harness
**Model:** opus — a misconfigured Vitest project silently skips the new suites, which would make every later test look green.

```sh
cd frontend && npm install --save dexie && npm install --save-dev fake-indexeddb
```

`dexie` is a **runtime** dependency (it ships in the bundle); `fake-indexeddb` is dev-only.
Note this is the first entry in a `dependencies` block — add one to `package.json` if absent.

Add a second Vitest project to `frontend/vite.config.ts` inside `test.projects`, after the
existing `server` project:

```ts
				{
					extends: './vite.config.ts',
					test: {
						// Dexie needs a real IndexedDB. `fake-indexeddb/auto` installs an in-memory
						// one on globalThis at import time, which is why it is a setup file rather
						// than an import inside each spec.
						name: 'idb',
						environment: 'node',
						setupFiles: ['./src/lib/sync/test-setup.ts'],
						include: ['src/lib/sync/**/*.test.ts']
					}
				}
```

and narrow the existing `server` project so the two do not both claim the sync specs — change
its `exclude` to:

```ts
						exclude: ['src/**/*.svelte.{test,spec}.{js,ts}', 'src/lib/sync/**']
```

Create `frontend/src/lib/sync/test-setup.ts`:

```ts
// A real IndexedDB implementation on globalThis, installed before any Dexie import. Dexie
// resolves the global at construction time, so this must be a setup file — importing it
// from inside a spec is too late for a module-level `new EvertoldDb()`.
import 'fake-indexeddb/auto';
```

### Step 2 — Client-side UUIDv7
**Model:** opus — must stay byte-compatible with the server's `uuid6.uuid7()`; a malformed id is a 422 the user never sees an explanation for.

Create `frontend/src/lib/sync/ids.ts`:

```ts
/**
 * RFC 9562 UUIDv7, generated on the device.
 *
 * `models/base.py:new_id` states the contract this has to honour: phase-5 clients mint ids
 * offline and the server accepts them as-is. So a row keeps one identity from the first
 * offline keystroke through the push that lands it — no id remapping, and therefore no
 * window in which a reference points at a row that does not exist yet.
 *
 * v7 rather than v4 because the layout is time-ordered: ids sort by creation time, which
 * keeps SQLite's b-tree inserts append-only (same reason the server picked it).
 */

/** Guards against two ids in the same millisecond colliding on their random tail. */
let lastMs = 0;
let counter = 0;

export function uuidv7(now: number = Date.now()): string {
	if (now === lastMs) counter += 1;
	else {
		lastMs = now;
		counter = 0;
	}

	const bytes = new Uint8Array(16);
	// 48-bit big-endian Unix milliseconds.
	const ms = BigInt(now);
	for (let i = 0; i < 6; i += 1) {
		bytes[i] = Number((ms >> BigInt(8 * (5 - i))) & 0xffn);
	}

	crypto.getRandomValues(bytes.subarray(6));

	// rand_a (12 bits) carries the same-millisecond counter so ordering stays strict even
	// when Date.now() does not advance between two calls.
	bytes[6] = (counter >> 8) & 0x0f;
	bytes[7] = counter & 0xff;

	// Version 7 in the high nibble of octet 6; RFC 4122 variant in the top bits of octet 8.
	bytes[6] = (bytes[6] & 0x0f) | 0x70;
	bytes[8] = (bytes[8] & 0x3f) | 0x80;

	const hex = Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('');
	return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}
```

### Step 3 — Dexie schema
**Model:** opus — the schema version is the one thing that cannot be changed later without a migration on every elder's device.

Create `frontend/src/lib/sync/db.ts`:

```ts
import Dexie, { type Table } from 'dexie';
import type { Entry } from '$lib/api/entries';

/**
 * A mirrored entry: the wire shape plus derived index columns.
 *
 * IndexedDB cannot index `null` or booleans, so `deleted_at` (nullable) and "is this a
 * conflict copy" get integer twins. Indexing `deleted_at` directly would leave every live
 * entry out of the index — the exact rows My Journal needs.
 */
export interface MirrorEntry extends Entry {
	is_deleted: 0 | 1;
	is_conflict: 0 | 1;
}

export type OutboxAction =
	| 'create'
	| 'update'
	| 'publish'
	| 'trash'
	| 'restore'
	| 'set_visibility';

export interface OutboxOp {
	/** Autoincrement. Push order, and what makes `update` -> `publish` stay in sequence. */
	seq?: number;
	/** The idempotency key the server ledgers in `sync_op`. Stable across every retry. */
	op_id: string;
	entity: 'entry';
	entity_id: string;
	action: OutboxAction;
	payload: Record<string, unknown>;
	/** Only set for `update`: the rev this edit was based on. Never bumped by coalescing. */
	base_rev: number | null;
	/** Failed pushes that were network errors. Drives the engine's backoff, not the UI. */
	attempts: number;
}

export interface MetaRow {
	key: string;
	value: unknown;
}

export const CURSOR_KEY = 'cursor';

/**
 * The mirror is disposable (docs/RESEARCH.md §2): iOS evicts script-writable storage, and a
 * Home-Screen PWA persists far better but is still not guaranteed. Everything here is
 * rebuildable from `/api/sync/pull {cursor: 0}`, so an eviction costs a re-pull and never a
 * memory. The outbox is the one exception — it holds writes the server has not seen yet —
 * which is why phase 4 asks for `navigator.storage.persist()`.
 */
export class EvertoldDb extends Dexie {
	entries!: Table<MirrorEntry, string>;
	outbox!: Table<OutboxOp, number>;
	meta!: Table<MetaRow, string>;

	constructor(name = 'evertold') {
		super(name);
		// Phases 6-7 add `prompts` and `life_facts` as version(2) — additive stores need no
		// upgrade function, so reserving names here is documentation, not schema.
		this.version(1).stores({
			entries: 'id, journal_id, is_deleted, is_conflict, conflict_of_entry_id, created_at',
			// `&op_id` is unique: a retried push must never enqueue a second row for one op.
			// The compound index is what `enqueue` coalesces on.
			outbox: '++seq, &op_id, [entity+entity_id+action], entity_id',
			meta: 'key'
		});
	}
}

/** The app's single connection. Tests construct their own named instance instead. */
export const db = new EvertoldDb();

/** Wire row -> mirror row. The derived columns exist only to be indexable. */
export function toMirrorEntry(entry: Entry): MirrorEntry {
	return {
		...entry,
		is_deleted: entry.deleted_at === null ? 0 : 1,
		is_conflict: entry.conflict_of_entry_id === null ? 0 : 1
	};
}
```

### Step 4 — Mirror
**Model:** opus — cursor advance must be atomic with row application, or a pull gap loses entries permanently.

Create `frontend/src/lib/sync/mirror.ts`:

```ts
import type { Entry } from '$lib/api/entries';
import { CURSOR_KEY, type EvertoldDb, type MirrorEntry, toMirrorEntry } from '$lib/sync/db';

export interface PullResponse {
	entries: Entry[];
	tombstones: { id: string; rev: number }[];
	new_cursor: number;
	has_more: boolean;
}

export async function readCursor(db: EvertoldDb): Promise<number> {
	const row = await db.meta.get(CURSOR_KEY);
	return typeof row?.value === 'number' ? row.value : 0;
}

/**
 * Apply one pull page: upsert rows, drop tombstoned ids, advance the cursor — all in one
 * transaction.
 *
 * Atomicity is the whole point. If the cursor advanced and the rows did not, the next pull
 * would ask for `rev > new_cursor` and those entries would never be sent again — a silently
 * missing memory, which is the failure this project cares about most.
 *
 * A tombstone means "forget this id": the row was trashed, or it is no longer visible to
 * this person. Both need the same local action, so they arrive as one list.
 */
export async function applyPull(db: EvertoldDb, page: PullResponse): Promise<void> {
	await db.transaction('rw', db.entries, db.meta, async () => {
		if (page.entries.length > 0) {
			await db.entries.bulkPut(page.entries.map(toMirrorEntry));
		}
		if (page.tombstones.length > 0) {
			await db.entries.bulkDelete(page.tombstones.map((stone) => stone.id));
		}
		await db.meta.put({ key: CURSOR_KEY, value: page.new_cursor });
	});
}

/** Upsert a single row the server just confirmed (a push ack). Does not touch the cursor:
 *  the pull that carries this rev is what may advance it. */
export async function putEntry(db: EvertoldDb, entry: Entry): Promise<void> {
	await db.entries.put(toMirrorEntry(entry));
}

/** My Journal's list: live entries, newest-written first, conflict copies excluded. */
export async function listMirrorEntries(
	db: EvertoldDb,
	journalId: string,
	options: { trashed?: boolean } = {}
): Promise<MirrorEntry[]> {
	const wanted = options.trashed === true ? 1 : 0;
	const rows = await db.entries.where('journal_id').equals(journalId).toArray();
	return rows
		.filter((row) => row.is_deleted === wanted && row.is_conflict === 0)
		.sort((a, b) => (a.created_at === b.created_at
			? b.id.localeCompare(a.id)
			: b.created_at.localeCompare(a.created_at)));
}

export function getMirrorEntry(db: EvertoldDb, entryId: string): Promise<MirrorEntry | undefined> {
	return db.entries.get(entryId);
}

/** Conflict copies awaiting a decision, newest first. Phase 5 renders these. */
export async function listConflicts(db: EvertoldDb, journalId: string): Promise<MirrorEntry[]> {
	const rows = await db.entries.where('journal_id').equals(journalId).toArray();
	return rows
		.filter((row) => row.is_conflict === 1 && row.is_deleted === 0)
		.sort((a, b) => b.created_at.localeCompare(a.created_at));
}

/**
 * Throw the mirror away and forget the cursor, so the next sync re-pulls from 0.
 *
 * The outbox is deliberately left alone: it holds writes the server has never seen, and
 * wiping it would lose exactly the unsynced draft CLAUDE.md forbids losing.
 */
export async function wipeMirror(db: EvertoldDb): Promise<void> {
	await db.transaction('rw', db.entries, db.meta, async () => {
		await db.entries.clear();
		await db.meta.delete(CURSOR_KEY);
	});
}
```

### Step 5 — Outbox
**Model:** opus — coalescing plus base_rev retention is the subtle correctness core of the whole feature.

Create `frontend/src/lib/sync/outbox.ts`:

```ts
import type { EvertoldDb, OutboxAction, OutboxOp } from '$lib/sync/db';
import { uuidv7 } from '$lib/sync/ids';

export interface EnqueueInput {
	entity_id: string;
	action: OutboxAction;
	payload: Record<string, unknown>;
	base_rev?: number | null;
}

/**
 * Queue an intent, coalescing repeats of the same action on the same entity.
 *
 * The editor autosaves roughly every 1.2s (`createAutosave`, DEFAULT_DELAY_MS). Appending
 * one op per tick would queue hundreds of full-body ops in a long offline session and — far
 * worse — let the device conflict with *itself*, because op N+1's base_rev would be stale
 * relative to op N's own effect.
 *
 * Two rules make coalescing safe:
 *
 *  1. The newest payload wins. It is a complete field set, not a delta, so replacing is
 *     exactly equivalent to applying both in order.
 *  2. `base_rev` is NEVER overwritten. It records the rev this device last saw from the
 *     server; refreshing it on each keystroke would defeat the conflict check entirely and
 *     silently overwrite another device's edit.
 *
 * The `op_id` is preserved too, so a coalesce that races an in-flight push cannot make the
 * server treat one intent as two.
 */
export async function enqueue(db: EvertoldDb, input: EnqueueInput): Promise<OutboxOp> {
	return db.transaction('rw', db.outbox, async () => {
		const existing = await db.outbox
			.where('[entity+entity_id+action]')
			.equals(['entry', input.entity_id, input.action])
			.first();

		if (existing !== undefined) {
			const merged: OutboxOp = { ...existing, payload: input.payload, attempts: 0 };
			await db.outbox.put(merged);
			return merged;
		}

		const op: OutboxOp = {
			op_id: uuidv7(),
			entity: 'entry',
			entity_id: input.entity_id,
			action: input.action,
			payload: input.payload,
			base_rev: input.base_rev ?? null,
			attempts: 0
		};
		op.seq = (await db.outbox.add(op)) as number;
		return op;
	});
}

/** The next batch to push, in enqueue order. */
export function claim(db: EvertoldDb, limit = 50): Promise<OutboxOp[]> {
	return db.outbox.orderBy('seq').limit(limit).toArray();
}

/**
 * Remove settled ops.
 *
 * Called for `applied`, `duplicate`, `conflict`, and `rejected` alike — all four are final
 * server answers. Keeping a rejected op would block every write queued behind it forever.
 */
export async function ack(db: EvertoldDb, opIds: string[]): Promise<void> {
	if (opIds.length === 0) return;
	await db.transaction('rw', db.outbox, async () => {
		await db.outbox.where('op_id').anyOf(opIds).delete();
	});
}

/** A push that never reached the server. The op stays queued; only its attempt count moves. */
export async function recordFailure(db: EvertoldDb, opIds: string[]): Promise<void> {
	if (opIds.length === 0) return;
	await db.transaction('rw', db.outbox, async () => {
		const ops = await db.outbox.where('op_id').anyOf(opIds).toArray();
		await db.outbox.bulkPut(ops.map((op) => ({ ...op, attempts: op.attempts + 1 })));
	});
}

export function pendingCount(db: EvertoldDb): Promise<number> {
	return db.outbox.count();
}

/** Whether a specific entry has unsynced writes — what the status chip reads. */
export async function isPending(db: EvertoldDb, entryId: string): Promise<boolean> {
	return (await db.outbox.where('entity_id').equals(entryId).count()) > 0;
}
```

### Step 6 — Unit tests
**Model:** haiku — fully specified by the Tests table; the suites themselves are the verifier.

Create three spec files. Each builds a **uniquely named** `EvertoldDb` per test and deletes it
in `afterEach`, so parallel specs never share one in-memory IndexedDB:

```ts
let db: EvertoldDb;
let n = 0;
beforeEach(() => {
	db = new EvertoldDb(`test-${Date.now()}-${n++}`);
});
afterEach(async () => {
	await db.delete();
});
```

- `frontend/src/lib/sync/ids.test.ts`
- `frontend/src/lib/sync/mirror.test.ts`
- `frontend/src/lib/sync/outbox.test.ts`

Note `vite.config.ts` sets `expect: { requireAssertions: true }` — every test must assert.

## Tests

| Test name | Setup | Expected result |
|---|---|---|
| `ids: matches the uuid v7 layout` | `uuidv7()` | Matches `/^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/` |
| `ids: sorts by creation time` | `uuidv7(1000)`, `uuidv7(2000)` | Lexicographic `<` holds |
| `ids: stays strictly ordered inside one millisecond` | 100 calls with `now` pinned to one value | 100 distinct ids, and the array equals its own sorted copy |
| `mirror: applyPull upserts entries and advances the cursor` | Empty db, page of 2 entries, `new_cursor: 7` | Both rows present; `readCursor` == 7 |
| `mirror: applyPull deletes tombstoned ids` | Seed 2 entries, apply a page tombstoning one | 1 row remains; the tombstoned id is gone; cursor advanced |
| `mirror: applyPull is atomic on failure` | Apply a page whose entries array contains a row missing `id` | `readCursor` still returns the **old** cursor (no partial advance) |
| `mirror: a second pull from the new cursor is additive` | Apply page A (cursor 3), then page B (cursor 9) | All rows from both pages present; cursor == 9 |
| `mirror: listMirrorEntries excludes trashed and conflict rows` | 1 live, 1 trashed, 1 conflict copy | Returns only the live one |
| `mirror: listMirrorEntries with trashed:true returns only the trash` | Same seed | Returns only the trashed one |
| `mirror: listMirrorEntries orders newest-written first` | 3 entries with distinct `created_at` | Descending by `created_at` |
| `mirror: listConflicts returns only conflict copies` | 1 live, 2 conflict copies | Returns the 2 |
| `mirror: wipeMirror clears rows and cursor but keeps the outbox` | Seed entries, cursor 5, and one outbox op | `entries.count()` == 0, `readCursor()` == 0, `pendingCount()` == 1 |
| `outbox: enqueue creates one op with a fresh op_id` | Empty db | 1 row; `op_id` matches the v7 pattern; `attempts` == 0 |
| `outbox: repeat updates coalesce to one row` | 3 `update` enqueues for one entry | `pendingCount()` == 1; payload is the **third**; `op_id` and `seq` equal the first's |
| `outbox: coalescing keeps the original base_rev` | Enqueue update with `base_rev: 4`, then again with `base_rev: 9` | Stored `base_rev` is **4** |
| `outbox: different actions on one entry stay separate and ordered` | `update` then `publish` for one entry | 2 rows; `claim()` returns update before publish |
| `outbox: different entities do not coalesce` | `update` on entry A and entry B | 2 rows |
| `outbox: ack removes settled ops` | 3 ops, ack 2 of the op_ids | 1 remains, and it is the un-acked one |
| `outbox: ack of an unknown op_id is a no-op` | 1 op, ack `['nope']` | Still 1 row, no throw |
| `outbox: recordFailure increments attempts and keeps the op` | 1 op, `recordFailure` twice | Still 1 row; `attempts` == 2 |
| `outbox: enqueue after a failure resets attempts` | Fail an op twice, then enqueue the same action again | `attempts` == 0; still 1 row |
| `outbox: isPending is true only for entries with queued ops` | Op on entry A | `isPending(A)` true, `isPending(B)` false |
| `outbox: replay is idempotent — ack then re-ack` | Enqueue, claim, ack, ack the same ids again | `pendingCount()` == 0, no throw |

## Verification

```sh
cd frontend && npm run test:unit -- --run
cd frontend && npm run lint && npm run check
```

`npm run test:unit -- --run` must report **both** the `server` and `idb` projects. If the `idb`
project reports 0 tests, the `include` glob or the `server` project's `exclude` is wrong — fix
that before moving on, because every later phase's tests live under `src/lib/sync/`.

Confirm nothing in the app changed: `npm run build` succeeds and `npx playwright test` still
passes unmodified (this phase adds no UI).
