import type { Table } from 'dexie';
import type { EvertoldDb, OutboxAction, OutboxOp } from '#lib/sync/db.ts';
import { uuidv7 } from '#lib/sync/ids.ts';
import { readAuth } from '#lib/sync/session.ts';

export interface EnqueueInput {
	/** Defaults to `'entry'` so existing callers are untouched. */
	entity?: 'entry' | 'prompt' | 'fact' | 'reaction';
	entity_id: string;
	action: OutboxAction;
	payload: Record<string, unknown>;
	base_rev?: number | null;
}

/**
 * How long *this* page load honours its own claim before `claim()` may hand the op out again.
 *
 * A claim is only ever released by `recordFailure`, so a push that never settles at all —
 * a fetch that hangs until the OS drops it — would otherwise leave that op marked forever and
 * never push it again. That is the loss this whole module exists to prevent, and it is worse
 * than the double-push the mark guards against: a reclaimed op carries its original `op_id`,
 * so a push that did land settles the retry as `duplicate` against the server's `sync_op`
 * ledger rather than writing a second memory.
 *
 * This timeout covers only the same-runtime case. A claim left behind by a page that is
 * *gone* is caught by `RUNTIME_ID` instead, immediately — see `isClaimHeld`.
 */
export const CLAIM_TIMEOUT_MS = 60_000;

/**
 * Who this page load is, for the purpose of owning claims. Minted once per JS runtime, which
 * is once per document: a hard navigation, a reload, or reopening the app gets a fresh one.
 *
 * The claim mark is durable (IndexedDB) but the code that releases it is not (`recordFailure`
 * runs in the runtime that pushed). So a document torn down mid-push — the elder taps Save,
 * is told "Your family can read this", and the next screen arrives as a full page load —
 * used to leave its `publish` op marked in-flight, and the *new* page would then decline to
 * push it for the rest of `CLAIM_TIMEOUT_MS`. A confirmed memory sat invisible to every
 * Viewer for up to a minute.
 *
 * Recording the owner makes that case exact rather than a race against a clock: nobody but
 * this runtime can settle this runtime's pushes, so a claim stamped with any other id has no
 * response coming and is free to reclaim now.
 */
export const RUNTIME_ID = uuidv7();

/** Claimed at all — the strict test `enqueue` needs. */
function isClaimed(op: OutboxOp): boolean {
	return op.claimed_at !== undefined && op.claimed_at !== null;
}

/**
 * Claimed by *this* page load and still within its timeout — the test `claim` needs.
 *
 * Both halves are required. A claim belonging to a runtime that no longer exists is not a
 * push in flight, it is a push that died: its `ack`/`recordFailure` can never run, so honouring
 * it only delays the write. Age alone cannot tell those apart, which is the whole of #19.
 *
 * `enqueue` deliberately uses the strict `isClaimed` instead, and that asymmetry holds for a
 * dead runtime too: the torn-down page may still have got its request to the server, so
 * coalescing a never-pushed payload into that row would put it under an `op_id` the ledger
 * already answers `duplicate` for, and `ack` would delete it unsent. Reclaiming the row as it
 * stands is safe — same `op_id`, same payload — but mutating it is not. Skipping it costs one
 * extra queued op; getting it wrong costs a memory.
 */
function isClaimHeld(op: OutboxOp, now: number): boolean {
	if (!isClaimed(op)) return false;
	if (op.claimed_by !== RUNTIME_ID) return false;
	return now - (op.claimed_at as number) < CLAIM_TIMEOUT_MS;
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
 * server treat one intent as two -- *except* when the existing row is currently claimed
 * (`claim()` has handed it to the network layer and a response is pending). Mutating a
 * claimed row's payload in place would be invisible to the caller pushing it: when that push
 * settles, `ack()` removes the op by `op_id` alone, deleting the newer payload along with it
 * even though the server never saw it. So a claimed row is left untouched and a fresh op is
 * queued instead, to be picked up on the next `claim()`.
 */
export async function enqueue(db: EvertoldDb, input: EnqueueInput): Promise<OutboxOp> {
	const entity = input.entity ?? 'entry';
	// `readAuth` (a `db.meta` read) runs *inside* this transaction rather than before it, and
	// the transaction is widened to cover `meta` alongside `outbox`. `adoptIdentity` transacts
	// over `meta` too, so IndexedDB serializes the two against each other: this call either
	// sees the pre-handoff session and stamps the row before the handoff's own transaction can
	// start, or the handoff has already fully committed by the time this one opens. Reading
	// `meta` outside this transaction left a window where a concurrent handoff could complete
	// in between, stamping a write for a person who had already signed out.
	return db.transaction('rw', db.outbox, db.meta, async () => {
		const auth = await readAuth(db);
		const personId = auth?.person_id ?? null;
		const existing = await db.outbox
			.where('[entity+entity_id+action]')
			.equals([entity, input.entity_id, input.action])
			.and((op) => !isClaimed(op))
			.first();

		if (existing !== undefined) {
			// `person_id` is never overwritten, same reasoning as `base_rev`: it names who
			// queued the intent, not who is signed in when a later edit coalesces into it.
			const merged: OutboxOp = { ...existing, payload: input.payload, attempts: 0 };
			await db.outbox.put(merged);
			return merged;
		}

		const op: OutboxOp = {
			op_id: uuidv7(),
			entity,
			entity_id: input.entity_id,
			action: input.action,
			payload: input.payload,
			base_rev: input.base_rev ?? null,
			attempts: 0,
			person_id: personId
		};
		op.seq = (await db.outbox.add(op)) as number;
		return op;
	});
}

/**
 * Run one optimistic local write (read the mirror row, write it back, `enqueue` its op) as a
 * single transaction. Every facade write goes through here.
 *
 * The engine writes a server row over the mirror only when the entity has no pending op. With
 * the mirror write and its op in separate transactions, that check can run between them, see
 * nothing pending, and put the older server row over what the writer just chose. Reading the
 * current row inside `work` also orders two quick writes to the same row: IndexedDB runs
 * overlapping readwrite transactions in the order they were opened, so the second always reads
 * what the first wrote.
 *
 * `work` may await only Dexie calls on `mirrorTable`, `outbox` and `meta`: anything else lets
 * the transaction commit early. Ask the engine to sync after this resolves, never inside it.
 */
export function localWrite<T>(
	db: EvertoldDb,
	mirrorTable: Table,
	work: () => Promise<T>
): Promise<T> {
	return db.transaction('rw', [mirrorTable, db.outbox, db.meta], work) as Promise<T>;
}

/**
 * The next batch to push, in enqueue order. Marks every returned op `claimed_at` so a
 * coalescing `enqueue()` for the same entity+action queues a fresh row rather than mutating
 * one that may already be in flight (see `enqueue`'s docstring), and so two overlapping
 * `claim()` calls split the queue instead of both pushing the same op. `recordFailure`
 * clears the mark so a retried op becomes claimable -- and coalescable -- again.
 *
 * A claim is treated as abandoned — and handed out again — when it belongs to another page
 * load (`RUNTIME_ID`) or when this page's own claim is older than `CLAIM_TIMEOUT_MS`. The
 * first is what lets a page torn down mid-push have its queue picked up by the very next one,
 * with no wait; the second is the backstop for a push that stalls without ever settling.
 *
 * Scoped to whoever this device currently remembers being signed in as: `adoptIdentity`
 * deliberately leaves another person's queued ops in the store across a handoff, and pushing
 * them under the wrong session is exactly what gets them rejected and then `ack()`'d away for
 * good. Only ops stamped with the current `person_id` are ever offered to the network.
 *
 * The `readAuth` lookup runs inside this transaction, widened to cover `meta` alongside
 * `outbox`, for the same reason `enqueue` does: it closes the window where a concurrent
 * `adoptIdentity` could land between reading the session and matching against it, which would
 * otherwise let this hand out an op under an identity that has already signed out.
 */
export async function claim(db: EvertoldDb, limit = 50): Promise<OutboxOp[]> {
	return db.transaction('rw', db.outbox, db.meta, async () => {
		const auth = await readAuth(db);
		const personId = auth?.person_id ?? null;
		const claimedAt = Date.now();
		const ops = await db.outbox
			.orderBy('seq')
			.filter((op) => !isClaimHeld(op, claimedAt) && op.person_id === personId)
			.limit(limit)
			.toArray();
		if (ops.length === 0) return ops;

		const claimed = ops.map((op) => ({ ...op, claimed_at: claimedAt, claimed_by: RUNTIME_ID }));
		await db.outbox.bulkPut(claimed);
		return claimed;
	});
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

/**
 * A push that never reached the server. The op stays queued, its attempt count moves, and
 * its claim is released so the next `claim()` -- or a coalescing `enqueue()` in the meantime
 * -- can pick it up again.
 */
export async function recordFailure(db: EvertoldDb, opIds: string[]): Promise<void> {
	if (opIds.length === 0) return;
	await db.transaction('rw', db.outbox, async () => {
		const ops = await db.outbox.where('op_id').anyOf(opIds).toArray();
		await db.outbox.bulkPut(
			ops.map((op) => ({ ...op, attempts: op.attempts + 1, claimed_at: null, claimed_by: null }))
		);
	});
}

export function pendingCount(db: EvertoldDb): Promise<number> {
	return db.outbox.count();
}

/** Whether a specific entry has unsynced writes — what the status chip reads. */
export async function isPending(db: EvertoldDb, entryId: string): Promise<boolean> {
	return (await db.outbox.where('entity_id').equals(entryId).count()) > 0;
}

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
