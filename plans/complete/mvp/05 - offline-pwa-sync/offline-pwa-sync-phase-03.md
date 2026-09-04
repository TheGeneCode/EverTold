# Plan: Offline PWA & Sync — Phase 3: Sync engine + mirror-first UI

## Phase Context

Phase 3 of 5. Phase 1 shipped the server's pull/push endpoints; phase 2 shipped the Dexie
mirror, the coalescing outbox, client UUIDv7, and their unit harness.

This phase connects them: the wire calls, a single-flight sync engine with backoff triggered by
`online` and `visibilitychange`, an offline-tolerant boot gate, mirror-first reads on every
journaler screen, and an editor that enqueues to the outbox instead of PATCHing. The phase-4
localStorage draft belt (`draftCache.ts`) is deleted — the outbox supersedes it. **This is the
phase that changes user-visible write behaviour.**

Run this after `offline-pwa-sync-phase-02.md` is complete and all its tests pass.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

See `strategy-offline-pwa-sync.md` for stack decisions and the architecture tree.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| HTTP + offline signal | `import { request, ApiError } from '$lib/api/client'` — **`ApiError.status === 0` already means "the network failed"** |
| Debounce engine (unchanged) | `import { createAutosave } from '$lib/journaler/autosave'` — its docstring already promises `saveFn` is injected for exactly this swap |
| Phase-2 data layer | `$lib/sync/db`, `$lib/sync/mirror`, `$lib/sync/outbox`, `$lib/sync/ids` |
| Boot routing (pure, keep as-is) | `import { decideBootRoute, decideLandingRoute } from '$lib/session'` |
| Screens to rewire | [routes/+layout.svelte](frontend/src/routes/+layout.svelte), [(journaler)/journal/+page.svelte](frontend/src/routes/(journaler)/journal/+page.svelte), [(journaler)/entries/[id]/+page.svelte](frontend/src/routes/(journaler)/entries/[id]/+page.svelte), [(journaler)/entries/[id]/edit/+page.svelte](frontend/src/routes/(journaler)/entries/[id]/edit/+page.svelte), [(journaler)/write/+page.svelte](frontend/src/routes/(journaler)/write/+page.svelte) |
| Editor to rewire | [lib/components/EntryEditor.svelte](frontend/src/lib/components/EntryEditor.svelte) — `saveFn`, `ensureEntryId`, `restoreCachedDraft` |
| Copy | [lib/strings.ts](frontend/src/lib/strings.ts) `editor.*`, `errors.*` |
| To delete | [lib/journaler/draftCache.ts](frontend/src/lib/journaler/draftCache.ts) + `draftCache.test.ts` |

## Approach

`syncOnce()` is the single unit of work: drain the outbox with one `/sync/push`, then pull
pages until `has_more` is false. Push before pull so a just-written entry comes back
authoritative in the same cycle. The loop is single-flight — a second trigger while a sync is
running returns the in-flight promise rather than starting a second one, which is the
difference between "reconnect" and "reconnect, tab focus, and a save all firing three
concurrent pushes".

Backoff is on the *engine*, not per-op: a network failure means the network is down, so
retrying op 2 sooner than op 1 buys nothing. Exponential from 1s to a 60s ceiling, reset to 0
on any success and on any `online` event — an elder walking back into Wi-Fi should not wait out
a 60s timer.

The boot gate stops treating a failed `fetchAuthStatus()` as fatal. It persists the last
successful `AuthStatus` in the Dexie `meta` table and, when the network fails, boots from it.
A real 401 (the network *worked* and said no) still signs out and wipes the mirror, so
revocation lands the moment the device is online.

Reads go mirror-first everywhere via `sync/entries.ts`. The mirror is the render source and
the network only refills it, so an offline screen is not a degraded mode — it is the same code
path.

## Implementation Steps

### Step 1 — Wire calls
**Model:** sonnet — thin, well-specified, modeled on `lib/api/entries.ts`.

Create `frontend/src/lib/sync/api.ts`:

```ts
import { request } from '$lib/api/client';
import type { OutboxOp } from '$lib/sync/db';
import type { PullResponse } from '$lib/sync/mirror';
import type { Entry } from '$lib/api/entries';

export type OpStatus = 'applied' | 'duplicate' | 'conflict' | 'rejected';

/** Mirrors `SyncOpResult` in backend/src/evertold/api/schemas.py. */
export interface OpResult {
	op_id: string;
	status: OpStatus;
	entry: Entry | null;
	conflict_entry: Entry | null;
	detail: string | null;
}

export function syncPull(cursor: number, limit = 200): Promise<PullResponse> {
	return request<PullResponse>('/sync/pull', { method: 'POST', body: { cursor, limit } });
}

export function syncPush(ops: OutboxOp[]): Promise<{ results: OpResult[] }> {
	return request<{ results: OpResult[] }>('/sync/push', {
		method: 'POST',
		// `seq` and `attempts` are local bookkeeping; sending them would fail validation.
		body: {
			ops: ops.map((op) => ({
				op_id: op.op_id,
				entity: op.entity,
				action: op.action,
				entity_id: op.entity_id,
				payload: op.payload,
				base_rev: op.base_rev
			}))
		}
	});
}
```

### Step 2 — Persisted session, for booting offline
**Model:** opus — an auth decision made without the network; getting revocation wrong is a security bug.

Create `frontend/src/lib/sync/session.ts`:

```ts
import type { AuthStatus } from '$lib/api/auth';
import { type EvertoldDb } from '$lib/sync/db';

const AUTH_KEY = 'auth';

export interface CachedAuth {
	status: AuthStatus;
	person_id: string;
	journal_id: string | null;
}

/**
 * Remember who the server last said we were, so the shell can boot with no network.
 *
 * `+layout.svelte` blocks all rendering on `fetchAuthStatus()`, which means without this the
 * app cannot start offline at all — the whole point of the phase.
 *
 * This is a cache of a server answer, never an authority. A *real* 401 (the request reached
 * the server and it said no) calls `forgetAuth` and wipes the mirror, so a Steward revoking a
 * device takes effect the instant that device has a connection. Only a network failure —
 * `ApiError.status === 0` — is allowed to fall back to this.
 */
export async function rememberAuth(db: EvertoldDb, auth: CachedAuth): Promise<void> {
	await db.meta.put({ key: AUTH_KEY, value: auth });
}

export async function readAuth(db: EvertoldDb): Promise<CachedAuth | null> {
	const row = await db.meta.get(AUTH_KEY);
	return (row?.value as CachedAuth | undefined) ?? null;
}

export async function forgetAuth(db: EvertoldDb): Promise<void> {
	await db.meta.delete(AUTH_KEY);
}
```

### Step 3 — The sync engine
**Model:** opus — concurrency, backoff, and result dispatch; a double-push here creates duplicate memories.

Create `frontend/src/lib/sync/engine.ts`:

```ts
import { ApiError } from '$lib/api/client';
import { db as defaultDb, type EvertoldDb } from '$lib/sync/db';
import { applyPull, putEntry, readCursor } from '$lib/sync/mirror';
import { ack, claim, pendingCount, recordFailure } from '$lib/sync/outbox';
import { syncPull, syncPush } from '$lib/sync/api';

export type SyncState = 'idle' | 'syncing' | 'offline';

export interface SyncEngine {
	/** Run one full cycle now. Single-flight: concurrent calls share one run. */
	syncNow(): Promise<void>;
	/** Start listening for `online` and `visibilitychange`. Returns a disposer. */
	start(): () => void;
	state(): SyncState;
	pending(): Promise<number>;
	subscribe(listener: (state: SyncState) => void): () => void;
}

export const BASE_BACKOFF_MS = 1_000;
export const MAX_BACKOFF_MS = 60_000;

export interface EngineOptions {
	db?: EvertoldDb;
	/** Injected so tests drive timing without waiting out real backoff. */
	now?: () => number;
}

export function createSyncEngine(options: EngineOptions = {}): SyncEngine {
	const db = options.db ?? defaultDb;
	const now = options.now ?? (() => Date.now());

	let inFlight: Promise<void> | null = null;
	let state: SyncState = 'idle';
	let failures = 0;
	let nextAttemptAt = 0;
	const listeners = new Set<(state: SyncState) => void>();

	function setState(next: SyncState): void {
		if (state === next) return;
		state = next;
		for (const listener of listeners) listener(next);
	}

	/** Exponential with a ceiling. Cleared on success and on `online` — someone walking back
	 *  into Wi-Fi must not wait out a minute-long timer. */
	function backoffMs(): number {
		return Math.min(BASE_BACKOFF_MS * 2 ** failures, MAX_BACKOFF_MS);
	}

	async function drainOutbox(): Promise<void> {
		for (;;) {
			const batch = await claim(db);
			if (batch.length === 0) return;

			const { results } = await syncPush(batch);
			// Every status is a final answer — applied, duplicate, conflict, and rejected
			// alike. A rejected op that stayed queued would block every write behind it
			// forever, and the server has already told us the entry is correct without it.
			await ack(db, results.map((result) => result.op_id));

			for (const result of results) {
				// The server's row is authoritative the moment it answers; writing it back
				// now means the chip can flip to "Shared" without waiting for the pull.
				if (result.entry !== null) await putEntry(db, result.entry);
				// A conflict copy is a real entry the Journaler must see. Phase 5 renders the
				// notice; putting it in the mirror here is what makes that possible.
				if (result.conflict_entry !== null) await putEntry(db, result.conflict_entry);
			}

			// A short batch means the outbox is drained.
			if (batch.length < 50) return;
		}
	}

	async function drainPull(): Promise<void> {
		for (;;) {
			const page = await syncPull(await readCursor(db));
			await applyPull(db, page);
			if (!page.has_more) return;
		}
	}

	async function run(): Promise<void> {
		try {
			// Push first: a just-written entry then comes back authoritative in the same
			// cycle, instead of being briefly outshone by a stale pulled copy.
			await drainOutbox();
			await drainPull();
			failures = 0;
			nextAttemptAt = 0;
			setState('idle');
		} catch (error) {
			if (error instanceof ApiError && error.status === 0) {
				// Being offline is a status, never an error (UX-PRINCIPLES §13). The ops stay
				// queued and the mirror is untouched.
				const batch = await claim(db);
				await recordFailure(db, batch.map((op) => op.op_id));
				failures += 1;
				nextAttemptAt = now() + backoffMs();
				setState('offline');
				return;
			}
			// A real HTTP failure (401, 500) is not an offline condition. Surface it as idle
			// and let the next trigger retry; the outbox is durable either way.
			failures += 1;
			nextAttemptAt = now() + backoffMs();
			setState('idle');
		}
	}

	function syncNow(): Promise<void> {
		// Single-flight. Reconnect + tab focus + a save can all fire within one tick, and
		// three concurrent pushes of the same batch is how one memory becomes three.
		if (inFlight !== null) return inFlight;
		if (now() < nextAttemptAt) return Promise.resolve();
		setState('syncing');
		inFlight = run().finally(() => {
			inFlight = null;
		});
		return inFlight;
	}

	return {
		syncNow,
		state: () => state,
		pending: () => pendingCount(db),
		subscribe(listener) {
			listeners.add(listener);
			return () => listeners.delete(listener);
		},
		start() {
			const onOnline = () => {
				// Clear the backoff outright: the OS just told us the network is back, which
				// is better information than any timer we set while it was down.
				failures = 0;
				nextAttemptAt = 0;
				void syncNow();
			};
			// visibilitychange is the reliable iOS signal (same reason EntryEditor uses it):
			// neither `unload` nor `pagehide` fires dependably there.
			const onVisible = () => {
				if (document.visibilityState === 'visible') void syncNow();
			};
			window.addEventListener('online', onOnline);
			document.addEventListener('visibilitychange', onVisible);
			void syncNow();
			return () => {
				window.removeEventListener('online', onOnline);
				document.removeEventListener('visibilitychange', onVisible);
			};
		}
	};
}

/** The app's engine. Tests build their own with an injected db. */
export const engine = createSyncEngine();
```

### Step 4 — Mirror-first entry facade
**Model:** opus — the seam every screen reads through; its semantics decide whether offline is invisible.

Create `frontend/src/lib/sync/entries.ts`:

```ts
import type { Entry, EntryDraft, Visibility } from '$lib/api/entries';
import { db, type MirrorEntry } from '$lib/sync/db';
import { engine } from '$lib/sync/engine';
import { uuidv7 } from '$lib/sync/ids';
import { getMirrorEntry, listMirrorEntries, putEntry } from '$lib/sync/mirror';
import { enqueue } from '$lib/sync/outbox';

/**
 * Every journaler read and write goes through here.
 *
 * Reads are mirror-only — not "mirror, then network on miss". A miss means the entry is not
 * in this device's mirror, and a network call would fail offline anyway; the sync engine is
 * what refills the mirror, on its own schedule. That is what makes offline the same code path
 * rather than a degraded mode.
 *
 * Writes apply optimistically to the mirror and queue an op. The screen updates instantly,
 * and the outbox is what eventually reconciles with the server.
 */
export function listEntries(
	journalId: string,
	options: { trashed?: boolean } = {}
): Promise<MirrorEntry[]> {
	return listMirrorEntries(db, journalId, options);
}

export function getEntry(entryId: string): Promise<MirrorEntry | undefined> {
	return getMirrorEntry(db, entryId);
}

/** Mint an entry locally. The id is final from this moment — no remapping after sync. */
export async function createEntry(journalId: string, draft: EntryDraft): Promise<Entry> {
	const nowIso = new Date().toISOString();
	const entry: Entry = {
		id: uuidv7(),
		journal_id: journalId,
		title: draft.title ?? null,
		body: draft.body ?? '',
		status: 'draft',
		visibility: draft.visibility ?? 'standing',
		occurred_precision: draft.occurred_precision ?? 'unknown',
		occurred_start: draft.occurred_start ?? null,
		occurred_end: draft.occurred_end ?? null,
		era_label: draft.era_label ?? null,
		answered_prompt_id: null,
		conflict_of_entry_id: null,
		created_at: nowIso,
		updated_at: nowIso,
		deleted_at: null,
		// rev 0 means "the server has never stamped this" — the same convention SyncMixin
		// uses. It is deliberately NOT sent as a base_rev.
		rev: 0
	};
	await putEntry(db, entry);
	await enqueue(db, {
		entity_id: entry.id,
		action: 'create',
		payload: { journal_id: journalId, ...draft }
	});
	void engine.syncNow();
	return entry;
}

export async function patchEntry(entryId: string, patch: EntryDraft): Promise<Entry> {
	const current = await getMirrorEntry(db, entryId);
	if (current === undefined) throw new Error(`Entry ${entryId} is not in the mirror`);

	const updated: Entry = { ...current, ...patch, updated_at: new Date().toISOString() };
	await putEntry(db, updated);
	await enqueue(db, {
		entity_id: entryId,
		action: 'update',
		payload: { ...patch },
		// The rev this edit was based on. `enqueue` keeps the FIRST one it sees across
		// coalesced updates, which is what makes the server's conflict check meaningful.
		// rev 0 (never stamped) sends null: there is no server version to race.
		base_rev: current.rev === 0 ? null : current.rev
	});
	void engine.syncNow();
	return updated;
}

async function simpleOp(
	entryId: string,
	action: 'publish' | 'trash' | 'restore',
	patch: Partial<Entry>
): Promise<Entry> {
	const current = await getMirrorEntry(db, entryId);
	if (current === undefined) throw new Error(`Entry ${entryId} is not in the mirror`);
	const updated: Entry = { ...current, ...patch };
	await putEntry(db, updated);
	await enqueue(db, { entity_id: entryId, action, payload: {} });
	void engine.syncNow();
	return updated;
}

export function publishEntry(entryId: string): Promise<Entry> {
	return simpleOp(entryId, 'publish', { status: 'published' });
}

export function trashEntry(entryId: string): Promise<Entry> {
	return simpleOp(entryId, 'trash', { deleted_at: new Date().toISOString() });
}

export function restoreEntry(entryId: string): Promise<Entry> {
	return simpleOp(entryId, 'restore', { deleted_at: null });
}

export async function setVisibility(
	entryId: string,
	visibility: Visibility,
	targets: { audience_ids?: string[]; person_ids?: string[] } = {}
): Promise<Entry> {
	const current = await getMirrorEntry(db, entryId);
	if (current === undefined) throw new Error(`Entry ${entryId} is not in the mirror`);
	const updated: Entry = { ...current, visibility };
	await putEntry(db, updated);
	await enqueue(db, {
		entity_id: entryId,
		action: 'set_visibility',
		payload: {
			visibility,
			audience_ids: targets.audience_ids ?? [],
			person_ids: targets.person_ids ?? []
		}
	});
	void engine.syncNow();
	return updated;
}
```

### Step 5 — Status chip
**Model:** sonnet — small and fully specified; the copy is dictated by UX-PRINCIPLES.

Add to `frontend/src/lib/strings.ts` under `editor` (keep `savingIdle`/`savingPending` — the
debounce still uses them):

```ts
		// §13 truth-telling: what actually happened, in the writer's terms. "Saved" alone
		// would be a half-truth while the text is still only on this phone.
		savedLocally: 'Saved on this device — will share when online',
		savedShared: 'Shared ✓',
```

Change `savingSaved` to `'Saved'` (unchanged) and **delete** `savingFailed` usage from the
chip path — a failed *network* save is now the ordinary offline state, not a failure. Keep the
string; phase 5 e2e asserts it is never shown while offline.

Create `frontend/src/lib/sync/status.ts`:

```ts
import { db } from '$lib/sync/db';
import { isPending } from '$lib/sync/outbox';

export type ChipState = 'hidden' | 'pending' | 'local' | 'shared';

/**
 * What the chip says about one entry.
 *
 * There is deliberately no "failed" state for a network problem. Offline is a status, never
 * an error dialog (UX-PRINCIPLES §13) — the text is durably in the outbox, so the honest
 * message is "not shared yet", not "we couldn't save that".
 */
export async function chipFor(entryId: string | null, typing: boolean): Promise<ChipState> {
	if (typing) return 'pending';
	if (entryId === null) return 'hidden';
	return (await isPending(db, entryId)) ? 'local' : 'shared';
}
```

### Step 6 — Offline-tolerant boot gate
**Model:** opus — currently the hard blocker: a rejected `fetchAuthStatus()` renders `boot-error` and nothing else.

Modify `frontend/src/routes/+layout.svelte`. Replace the first `$effect`'s `.catch(() => (failed = true))` with a handler that distinguishes network failure from a real answer:

```ts
	import { ApiError } from '$lib/api/client';
	import { db } from '$lib/sync/db';
	import { engine } from '$lib/sync/engine';
	import { forgetAuth, readAuth, rememberAuth } from '$lib/sync/session';
	import { wipeMirror } from '$lib/sync/mirror';

	/**
	 * Boot without a network.
	 *
	 * Only `ApiError.status === 0` — the request never reached anyone — may fall back to the
	 * remembered session. A 401 means the server *answered* and said no, so the cached auth
	 * and the mirror are both dropped: a Steward revoking a device takes effect the moment
	 * that device has a connection.
	 */
	async function bootStatus(): Promise<AuthStatus | null> {
		try {
			const status = await fetchAuthStatus();
			if (status.signed_in) {
				const [person, journals] = await Promise.all([fetchMe(), listJournals()]);
				const own = journals.find((j) => j.journaler_person_id === person.id);
				await rememberAuth(db, {
					status,
					person_id: person.id,
					journal_id: own?.id ?? null
				});
			} else {
				await forgetAuth(db);
				await wipeMirror(db);
			}
			return status;
		} catch (error) {
			if (error instanceof ApiError && error.status === 0) {
				const cached = await readAuth(db);
				return cached?.status ?? null;
			}
			if (error instanceof ApiError && error.status === 401) {
				await forgetAuth(db);
				await wipeMirror(db);
			}
			return null;
		}
	}
```

Rewrite the first `$effect` body to `bootStatus().then(...)`, treating a `null` result as the
existing `failed = true` path and a non-null result exactly as today. Also skip
`routeFromRoot`'s network calls when offline — guard its body with the cached
`journal_id`/`is_steward` from `readAuth` when `fetchMe()` rejects with status 0.

Start the engine once the shell is ready, in the same `$effect` that sets `ready = true`:

```ts
	// Started after boot, not at module load: a signed-out visitor has nothing to sync, and
	// starting earlier would fire a push before we know who we are.
	$effect(() => {
		if (!ready) return;
		return engine.start();
	});
```

### Step 7 — Rewire the editor and the journaler screens; delete draftCache
**Model:** opus — replaces the write path on every screen an elder touches; a mistake here loses writing.

**7a. `frontend/src/lib/components/EntryEditor.svelte`.**
- Change the import to `$lib/sync/entries` (`createEntry`, `patchEntry`).
- Delete the `draftCache` import and every call (`writeDraft`, `clearDraft`, `readDraft`,
  `draftKey`) and delete the whole `restoreCachedDraft` function and its `onMount` call. Replace
  its docstring role with a comment on `saveFn`:

```ts
	const autosave = createAutosave<EntryFields>({
		// The outbox replaces the phase-4 localStorage draft belt entirely. `patchEntry`
		// writes the mirror and queues a durable op *before* any network call, so text that
		// never reaches the server is already safe on disk and reloads intact — the same
		// guarantee draftCache gave, now with a path back to the server.
		saveFn: async (value) => {
			const id = await ensureEntryId(value);
			current = await patchEntry(id, value);
		},
		onStatus: (next) => (saveStatus = next)
	});
```

- Keep `ensureEntryId`, `creating`, the `visibilitychange` flush, and `beforeNavigate` exactly
  as they are.
- Replace the `statusText` derivation with the phase-5 chip. Hold chip state in `$state` and
  refresh it whenever `saveStatus` or `entryId` changes:

```ts
	let chip = $state<ChipState>('hidden');
	$effect(() => {
		const status = saveStatus;
		const id = entryId;
		void chipFor(id, status === 'pending').then((next) => (chip = next));
	});
	const statusText = $derived(
		{
			hidden: '',
			pending: strings.editor.savingPending,
			local: strings.editor.savedLocally,
			shared: strings.editor.savedShared
		}[chip]
	);
```

Also subscribe to the engine so the chip flips to "Shared ✓" when a background sync lands:
`$effect(() => engine.subscribe(() => void chipFor(entryId, false).then((n) => (chip = n))));`

**7b. Screens.** In each of the four journaler routes, change the import of `listEntries` /
`getEntry` / `restoreEntry` / `trashEntry` from `$lib/api/entries` to `$lib/sync/entries` and
adapt the call shape:

- [journal/+page.svelte](frontend/src/routes/(journaler)/journal/+page.svelte): replace
  `listEntries(own.id, trash ? { status: 'trashed' } : { order: 'written' })` with
  `listEntries(own.id, { trashed: trash })` — the mirror helper already sorts written-newest-first
  and already filters the trash, so the `order` and `status` options are gone. Resolve the
  journal id from `readAuth(db)` first and fall back to `fetchMe()`/`listJournals()` only when
  the cache is empty, so the screen renders offline.
- [entries/[id]/+page.svelte](frontend/src/routes/(journaler)/entries/[id]/+page.svelte) and
  [entries/[id]/edit/+page.svelte](frontend/src/routes/(journaler)/entries/[id]/edit/+page.svelte):
  `getEntry` now resolves `MirrorEntry | undefined`; treat `undefined` as the existing
  not-found path rather than catching a rejection.
- [write/+page.svelte](frontend/src/routes/(journaler)/write/+page.svelte): resolve the journal
  id from `readAuth(db)` before falling back to the network, so Write opens offline.

**7c. Delete** `frontend/src/lib/journaler/draftCache.ts` and
`frontend/src/lib/journaler/draftCache.test.ts`. Confirm with
`grep -rn "draftCache" frontend/src frontend/e2e` returning nothing.

`frontend/src/lib/api/entries.ts` **stays** — it is the wire layer `sync/api.ts` types against
and phase 8's viewer screens will use it directly.

### Step 8 — Engine and facade tests
**Model:** haiku — fully specified by the Tests table, with the phase-2 harness already in place.

Create `frontend/src/lib/sync/engine.test.ts` and `frontend/src/lib/sync/entries.test.ts`.
Stub `$lib/sync/api` with `vi.mock` so no real fetch runs; simulate offline by rejecting with
`new ApiError(0, 'offline')`.

## Tests

| Test name | Setup | Expected result |
|---|---|---|
| `engine: enqueue -> sync -> ack clears the outbox` | 1 queued op; push resolves `applied` | `pendingCount()` == 0; mirror holds the server's returned row |
| `engine: an applied result writes the server row into the mirror` | Push returns an entry with `rev: 12` | Mirror row's `rev` == 12 |
| `engine: a conflict result mirrors both rows` | Push returns `conflict` with `entry` + `conflict_entry` | Both ids are in the mirror; the copy has `is_conflict === 1` |
| `engine: a rejected op is acked, not retried` | Push returns `rejected` | `pendingCount()` == 0; a second `syncNow()` issues no push for that op |
| `engine: a network failure keeps ops queued and sets offline` | `syncPush` rejects with `ApiError(0)` | `pendingCount()` unchanged; `state()` == `'offline'`; `attempts` == 1 |
| `engine: retry after failure succeeds and clears state` | Fail once, then resolve; advance injected `now` past the backoff | `pendingCount()` == 0; `state()` == `'idle'` |
| `engine: backoff suppresses a sync before its window` | Fail once; call `syncNow()` with `now` unadvanced | `syncPush` was called exactly once total |
| `engine: an online event clears the backoff immediately` | Fail once, dispatch `window` `online`, do not advance `now` | A second push is attempted |
| `engine: concurrent syncNow calls share one run` | Slow-resolving push; call `syncNow()` 3× | `syncPush` called once |
| `engine: replaying the same op id is safe` | Push returns `duplicate` | Op is acked; mirror unchanged; no throw |
| `engine: pull advances the cursor and applies tombstones` | Pull page with 1 entry + 1 tombstone, `new_cursor: 5` | Mirror reflects both; `readCursor()` == 5 |
| `engine: pull pages until has_more is false` | Page 1 `has_more: true`, page 2 false | `syncPull` called twice, second with page 1's cursor |
| `engine: push runs before pull` | Both stubbed with call-order recording | Push call index < pull call index |
| `entries: createEntry mirrors optimistically and queues a create` | Empty db | Mirror has the row with `rev === 0`; outbox has 1 `create` op with a matching `entity_id` |
| `entries: patchEntry sends the mirrored rev as base_rev` | Seed a mirror row with `rev: 4`, patch it | Queued op's `base_rev` == 4 |
| `entries: patchEntry on an unsynced row sends a null base_rev` | Seed a row with `rev: 0`, patch it | Queued op's `base_rev` is `null` |
| `entries: repeated patches coalesce to one op` | Patch 3× | 1 outbox row; mirror body is the third; `base_rev` still the original |
| `entries: trashEntry hides the row from listEntries` | Seed 1 live entry, trash it | `listEntries(j)` empty; `listEntries(j, {trashed:true})` has 1 |
| `entries: listEntries reads the mirror with no network` | Seed 3 rows; stub `syncPull` to reject with `ApiError(0)` | Returns 3 rows, does not throw |
| `session: readAuth returns what rememberAuth stored` | Remember, then read | Deep-equal round trip |
| `session: forgetAuth clears it` | Remember, forget, read | `null` |

## Verification

```sh
cd frontend && npm run test:unit -- --run
cd frontend && npm run lint && npm run check
cd frontend && npm run build
cd frontend && npx playwright test        # existing specs must still pass unmodified
```

The existing `journaler-write.spec.ts` waits on the "Saved" chip via `e2e/journaler.ts:writeBody`.
That copy changes in this phase — update `writeBody` to wait on `strings.editor.savedShared`
instead, and confirm `journaler-publish.spec.ts` and `journaler-trash.spec.ts` still pass.

Manual smoke: `just serve-prod`, sign in as a Journaler, write an entry, then in devtools set
Network → Offline and write a second one. Both must render in My Journal; reload while still
offline and both must still be there; go back online and both must appear on the server exactly
once.
