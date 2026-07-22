import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import type { EvertoldDb } from '$lib/sync/db';
import { ack, claim, enqueue, isPending, pendingCount, recordFailure } from '$lib/sync/outbox';
import { freshDb } from '$lib/sync/test-helpers';

/**
 * Coalescing is the correctness core of the feature, not a size optimisation: the server
 * applies a batch sequentially, so two `update` ops on one entry that both carry the
 * original `base_rev` would make the device conflict with itself. One queued op per
 * (entity, id, action) is what prevents that — and the retained `base_rev` is what keeps the
 * conflict check meaningful against *another* device.
 */

const UUID_V7 = /^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;

let db: EvertoldDb;

beforeEach(() => {
	db = freshDb();
});

afterEach(async () => {
	await db.delete();
});

describe('enqueue', () => {
	it('creates one op with a fresh op_id', async () => {
		const op = await enqueue(db, {
			entity_id: 'entry-a',
			action: 'update',
			payload: { body: 'one' }
		});

		expect(await pendingCount(db)).toBe(1);
		expect(op.op_id).toMatch(UUID_V7);
		expect(op.attempts).toBe(0);
	});

	it('coalesces repeat updates into one row', async () => {
		const first = await enqueue(db, {
			entity_id: 'entry-a',
			action: 'update',
			payload: { body: 'one' }
		});
		await enqueue(db, { entity_id: 'entry-a', action: 'update', payload: { body: 'two' } });
		await enqueue(db, { entity_id: 'entry-a', action: 'update', payload: { body: 'three' } });

		const [op] = await claim(db);
		expect(await pendingCount(db)).toBe(1);
		expect(op.payload).toEqual({ body: 'three' });
		expect(op.op_id).toBe(first.op_id);
		expect(op.seq).toBe(first.seq);
	});

	it('keeps the original base_rev when coalescing', async () => {
		await enqueue(db, {
			entity_id: 'entry-a',
			action: 'update',
			payload: { body: 'one' },
			base_rev: 4
		});
		await enqueue(db, {
			entity_id: 'entry-a',
			action: 'update',
			payload: { body: 'two' },
			base_rev: 9
		});

		const [op] = await claim(db);
		expect(op.base_rev).toBe(4);
	});

	it('keeps different actions on one entry separate and ordered', async () => {
		await enqueue(db, { entity_id: 'entry-a', action: 'update', payload: { body: 'one' } });
		await enqueue(db, { entity_id: 'entry-a', action: 'publish', payload: {} });

		const ops = await claim(db);
		expect(ops.map((op) => op.action)).toEqual(['update', 'publish']);
	});

	it('does not coalesce across entities', async () => {
		await enqueue(db, { entity_id: 'entry-a', action: 'update', payload: { body: 'one' } });
		await enqueue(db, { entity_id: 'entry-b', action: 'update', payload: { body: 'two' } });

		expect(await pendingCount(db)).toBe(2);
	});

	it('resets attempts when a failed op is enqueued again', async () => {
		const op = await enqueue(db, {
			entity_id: 'entry-a',
			action: 'update',
			payload: { body: 'one' }
		});
		await recordFailure(db, [op.op_id]);
		await recordFailure(db, [op.op_id]);

		await enqueue(db, { entity_id: 'entry-a', action: 'update', payload: { body: 'two' } });

		const ops = await claim(db);
		expect(ops).toHaveLength(1);
		expect(ops[0].attempts).toBe(0);
	});
});

describe('ack', () => {
	it('removes settled ops', async () => {
		const a = await enqueue(db, { entity_id: 'entry-a', action: 'update', payload: {} });
		const b = await enqueue(db, { entity_id: 'entry-b', action: 'update', payload: {} });
		const c = await enqueue(db, { entity_id: 'entry-c', action: 'update', payload: {} });

		await ack(db, [a.op_id, c.op_id]);

		const ops = await claim(db);
		expect(ops.map((op) => op.op_id)).toEqual([b.op_id]);
	});

	it('is a no-op for an unknown op_id', async () => {
		await enqueue(db, { entity_id: 'entry-a', action: 'update', payload: {} });

		await ack(db, ['nope']);

		expect(await pendingCount(db)).toBe(1);
	});

	it('is idempotent when the same ids are acked twice', async () => {
		await enqueue(db, { entity_id: 'entry-a', action: 'update', payload: {} });
		const ops = await claim(db);
		const opIds = ops.map((op) => op.op_id);

		await ack(db, opIds);
		await ack(db, opIds);

		expect(await pendingCount(db)).toBe(0);
	});
});

describe('recordFailure', () => {
	it('increments attempts and keeps the op queued', async () => {
		const op = await enqueue(db, { entity_id: 'entry-a', action: 'update', payload: {} });

		await recordFailure(db, [op.op_id]);
		await recordFailure(db, [op.op_id]);

		const ops = await claim(db);
		expect(ops).toHaveLength(1);
		expect(ops[0].attempts).toBe(2);
	});
});

describe('isPending', () => {
	it('is true only for entries with queued ops', async () => {
		await enqueue(db, { entity_id: 'entry-a', action: 'update', payload: {} });

		expect(await isPending(db, 'entry-a')).toBe(true);
		expect(await isPending(db, 'entry-b')).toBe(false);
	});
});
