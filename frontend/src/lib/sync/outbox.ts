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
