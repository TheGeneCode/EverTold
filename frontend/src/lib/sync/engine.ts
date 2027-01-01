import { uploadAttachment } from '#lib/api/attachments.ts';
import { ApiError } from '#lib/api/client.ts';
import { syncPull, syncPush } from '#lib/sync/api.ts';
import { db as defaultDb, type EvertoldDb, type OutboxOp } from '#lib/sync/db.ts';
import {
	applyPull,
	dropReaction,
	flushDeferredPulls,
	putEntry,
	putFact,
	putPrompt,
	putReaction,
	readCursor
} from '#lib/sync/mirror.ts';
import { ack, claim, pendingCount, pendingEntityIds, recordFailure } from '#lib/sync/outbox.ts';
import { readResyncSeen, recordResyncSeen, resetCursor } from '#lib/sync/reach.ts';
import { drainUploads, pendingUploadCount } from '#lib/sync/uploads.ts';

export type SyncState = 'idle' | 'syncing' | 'offline';

export interface SyncEngine {
	/** Run one full cycle now. Single-flight: concurrent calls share one run. */
	syncNow(): Promise<void>;
	/** Start listening for `online` and `visibilitychange`. Returns a disposer. */
	start(): () => void;
	/** Drop any armed retry. The `start()` disposer calls this; tests call it directly. */
	stop(): void;
	state(): SyncState;
	pending(): Promise<number>;
	subscribe(listener: (state: SyncState) => void): () => void;
}

export const BASE_BACKOFF_MS = 1_000;
export const MAX_BACKOFF_MS = 60_000;

/** How many ops one `/sync/push` carries. The server's envelope caps a batch at 200. */
export const PUSH_BATCH_SIZE = 50;

export interface EngineOptions {
	db?: EvertoldDb;
	/** Injected so tests drive timing without waiting out real backoff. */
	now?: () => number;
	/** Injected so tests can fake the recording upload. */
	upload?: typeof uploadAttachment;
}

export function createSyncEngine(options: EngineOptions = {}): SyncEngine {
	const db = options.db ?? defaultDb;
	const now = options.now ?? (() => Date.now());

	let inFlight: Promise<void> | null = null;
	let state: SyncState = 'idle';
	let failures = 0;
	let nextAttemptAt = 0;
	/**
	 * The ops handed to the network by the current cycle, kept so a failure can release their
	 * claims. Re-claiming them would return nothing — `claim()` skips a held claim — so the
	 * attempt count would never move and the rows would sit unpushable until the claim aged out.
	 */
	let outstanding: OutboxOp[] = [];
	/** Whether this cycle settled at least one op, so a follow-up run can make progress too. */
	let acked = false;
	/** Whether `syncNow` was called while this cycle ran: its write may have missed the drain. */
	let joined = false;
	let retryTimer: ReturnType<typeof setTimeout> | null = null;
	const listeners = new Set<(state: SyncState) => void>();

	function clearRetry(): void {
		if (retryTimer === null) return;
		clearTimeout(retryTimer);
		retryTimer = null;
	}

	/**
	 * Wake the engine up when the backoff expires.
	 *
	 * Without this, backoff means "wait for the next `online` or tab focus" — and a desktop tab
	 * that is never blurred gets neither, so one failed attempt could strand a queued memory
	 * indefinitely. The timer is what makes "retry in 1s, then 2s, then 4s" true.
	 */
	function scheduleRetry(): void {
		if (retryTimer !== null) return;
		retryTimer = setTimeout(
			() => {
				retryTimer = null;
				void syncNow();
			},
			Math.max(0, nextAttemptAt - now())
		);
	}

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
			const batch = await claim(db, PUSH_BATCH_SIZE);
			if (batch.length === 0) return;
			outstanding = batch;

			const { results } = await syncPush(batch);
			// Every status is a final answer — applied, duplicate, conflict, and rejected
			// alike. A rejected op that stayed queued would block every write behind it
			// forever, and the server has already told us the entry is correct without it.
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

			// `ack` has already run by the time this loop executes, and nothing guarantees
			// `results` stays index-aligned with `batch` downstream — pair them by `op_id`
			// instead, the way `api/sync.py` pairs `payload.ops` with its outcomes server-side.
			const opById = new Map(batch.map((op) => [op.op_id, op]));

			// The server's row is authoritative *as of this op* — but the writer may have made a
			// newer local write to the same entity while the push was in flight (ticking a reader
			// right after the empty-selection fallback queued `private`). That write is already
			// in the mirror and still queued; writing this older snapshot over it would revert
			// what the writer sees until the newer op's own result lands, and anything reading
			// the mirror in between (Save's confirmation, `publishEntry`) would act on the stale
			// value. So skip any row whose entity still has a pending op — that op's result
			// carries the newer authoritative row. Same rule `applyPull` enforces for pulls
			// (mirror.ts `applyEntityPage`). One transaction with the outbox, so no local
			// enqueue can slip between the pending check and the write.
			await db.transaction(
				'rw',
				[db.entries, db.prompts, db.facts, db.reactions, db.outbox],
				async () => {
					const touched = new Set<string>();
					for (const result of results) {
						const op = opById.get(result.op_id);
						if (op !== undefined) touched.add(op.entity_id);
						for (const row of [
							result.entry,
							result.conflict_entry,
							result.prompt,
							result.fact,
							result.reaction
						]) {
							if (row !== null) touched.add(row.id);
						}
					}
					const pending = await pendingEntityIds(db, [...touched]);
					const settled = (row: { id: string }): boolean => !pending.has(row.id);

					for (const result of results) {
						// Writing the server's row back now means the chip can flip to "Safe"
						// without waiting for the pull.
						if (result.entry !== null && settled(result.entry)) await putEntry(db, result.entry);
						// A conflict copy is a real entry the Journaler must see. Phase 5 renders the
						// notice; putting it in the mirror here is what makes that possible.
						if (result.conflict_entry !== null && settled(result.conflict_entry)) {
							await putEntry(db, result.conflict_entry);
						}
						if (result.prompt !== null && settled(result.prompt)) {
							await putPrompt(db, result.prompt);
						}
						if (result.fact !== null && settled(result.fact)) await putFact(db, result.fact);
						// A reaction is keyed on (entry, person, emoji) under a UNIQUE index, so the
						// server may answer with a row this person minted on another device — a
						// different id for the same intent. Write the authoritative row first, then
						// drop the local guess: a reader between the two sees one row, never none.
						// `result.reaction === null` is a real "applied" outcome (a clear with nothing
						// to clear); the optimistic local tombstone is already the right end state, so
						// there is nothing to do. Do not "fix" this into an error branch. A newer
						// local op on the local guess's id skips both halves, for the rule above.
						const op = opById.get(result.op_id);
						if (
							result.reaction !== null &&
							settled(result.reaction) &&
							(op === undefined || !pending.has(op.entity_id))
						) {
							await putReaction(db, result.reaction);
							if (op !== undefined && result.reaction.id !== op.entity_id) {
								await dropReaction(db, op.entity_id);
							}
						}
					}
				}
			);

			// Deliberately no "short batch means drained" shortcut: the editor enqueues while
			// this loop awaits the network, and the elder's last keystroke landing in the very
			// next claim is what lets the chip reach "Safe ✓" without a tab switch. The loop
			// still terminates — `claim()` returns nothing once every row is acked or held.
		}
	}

	async function drainPull(): Promise<void> {
		// One restart per drain: a server that kept answering `resync` must not spin this loop.
		let restarted = false;
		for (;;) {
			// `resync_seen` is re-read every page: a sweep's later pages must echo the marker its
			// first page stored, or the server would ask for a resync again on each of them.
			const page = await syncPull(await readCursor(db), await readResyncSeen(db));
			if (page.resync === true) {
				if (restarted) return;
				restarted = true;
				// What this person may read changed without any row moving (a group edit, a new
				// grant). Restart from 0: the server re-sends what they can now read and
				// tombstones what they no longer may. Parked rows in deferredPulls stay valid.
				// The marker is stored before the cursor reset so the restarted pull echoes it.
				if (typeof page.resync_rev === 'number') {
					await recordResyncSeen(db, page.resync_rev, { monotonic: false });
				}
				await resetCursor(db);
				continue;
			}
			await applyPull(db, page);
			if (!page.has_more) return;
		}
	}

	async function run(): Promise<void> {
		outstanding = [];
		acked = false;
		try {
			// Push first: a just-written entry then comes back authoritative in the same
			// cycle, instead of being briefly outshone by a stale pulled copy.
			await drainOutbox();
			// Uploads after the outbox so the entry exists server-side; before the pull so the
			// new attachment's metadata lands in the mirror in this same cycle.
			await drainUploads(db, options.upload ?? uploadAttachment);
			await drainPull();
			failures = 0;
			nextAttemptAt = 0;
			clearRetry();
			setState('idle');
		} catch (error) {
			// Release the claims either way. The ops themselves stay queued — that is the
			// durability promise — but a row left marked in-flight is unpushable until its
			// claim ages out, and an elder should never wait a minute for a retry.
			await recordFailure(
				db,
				outstanding.map((op) => op.op_id)
			);
			outstanding = [];
			failures += 1;
			nextAttemptAt = now() + backoffMs();
			// Being offline is a status, never an error (UX-PRINCIPLES §13). A real HTTP
			// failure (401, 500) is *not* an offline condition, so it surfaces as idle and
			// waits for the next trigger; the outbox is durable either way.
			setState(error instanceof ApiError && error.status === 0 ? 'offline' : 'idle');
			scheduleRetry();
		}
	}

	function syncNow(): Promise<void> {
		// Single-flight. Reconnect + tab focus + a save can all fire within one tick, and
		// three concurrent pushes of the same batch is how one memory becomes three.
		if (inFlight !== null) {
			joined = true;
			return inFlight;
		}
		if (now() < nextAttemptAt) {
			// Suppressed, not dropped. A write made during someone else's backoff window — a
			// stale 401 from before sign-in is the common one — must still reach the server.
			scheduleRetry();
			return Promise.resolve();
		}
		joined = false;
		setState('syncing');
		const started = run().finally(() => {
			inFlight = null;
		});
		inFlight = started;
		// A write enqueued after `drainOutbox` gave up but before the cycle ended belongs to
		// no batch we pushed. Chasing it here is what keeps the status chip honest instead of
		// stalling on "Saved on this device" until the next tab focus. Only when this cycle
		// settled something or a caller joined it: each such reason is spent by one follow-up,
		// so an op that cannot move (another person's) never keeps the engine spinning.
		void started.then(async () => {
			if (!(acked || joined) || state !== 'idle') return;
			try {
				// Queued uploads only: stuck rows cannot move, so counting them would spin the engine.
				if ((await pendingCount(db)) + (await pendingUploadCount(db)) > 0) void syncNow();
			} catch {
				// A database closed or deleted mid-chase has nothing left to chase; the next
				// trigger (online, focus) starts a fresh cycle.
			}
		});
		return started;
	}

	return {
		syncNow,
		stop: clearRetry,
		state: () => state,
		// Queued recordings count as unsynced: an app update must not reload over one.
		pending: async () => (await pendingCount(db)) + (await pendingUploadCount(db)),
		subscribe(listener) {
			listeners.add(listener);
			return () => {
				listeners.delete(listener);
			};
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
				// An armed retry outlives its listeners otherwise, and would wake a torn-down
				// engine — in tests, after the fake db is gone.
				clearRetry();
			};
		}
	};
}

/** The app's engine. Tests build their own with an injected db. */
export const engine = createSyncEngine();
