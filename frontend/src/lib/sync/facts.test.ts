import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { LifeFactInput } from '#lib/api/facts.ts';
import { syncPull, syncPush } from '#lib/sync/api.ts';
import { db } from '#lib/sync/db.ts';
import {
	confirmFact,
	getFact,
	listConfirmedFacts,
	listFacts,
	restoreFact,
	saveFact,
	trashFact
} from '#lib/sync/facts.ts';
import { putFact } from '#lib/sync/mirror.ts';
import { enqueue, isPending } from '#lib/sync/outbox.ts';
import { makeFact } from '#lib/sync/test-helpers.ts';

// Same contract as prompts.test.ts's facade tests: mirror + outbox, then *ask* the engine to
// sync, so these assertions are about the queue rather than a race with it.
vi.mock('#lib/sync/engine.ts', () => ({ engine: { syncNow: vi.fn(() => Promise.resolve()) } }));
vi.mock('#lib/sync/api.ts', () => ({ syncPull: vi.fn(), syncPush: vi.fn() }));

const RUTH: LifeFactInput = { kind: 'person', name: 'Ruth', relation: 'sibling' };

describe('mirror-first fact facade', () => {
	beforeEach(async () => {
		vi.clearAllMocks();
		await db.facts.clear();
		await db.outbox.clear();
		await db.meta.clear();
	});

	it('saveFact mirrors optimistically and queues one create op', async () => {
		const created = await saveFact('journal-1', RUTH);

		expect(await getFact(created.id)).toMatchObject({
			journal_id: 'journal-1',
			kind: 'person',
			name: 'Ruth',
			relation: 'sibling',
			status: 'confirmed',
			is_deleted: 0
		});
		const ops = await db.outbox.toArray();
		expect(ops).toHaveLength(1);
		expect(ops[0]).toMatchObject({ entity: 'fact', action: 'create', entity_id: created.id });
		expect(ops[0].payload).toMatchObject({ journal_id: 'journal-1', kind: 'person', name: 'Ruth' });
	});

	it('saveFact against an existing mirror id queues an update, not a create', async () => {
		await putFact(db, makeFact({ id: 'f1', name: 'Ruth' }));

		await saveFact('journal-1', { kind: 'person', name: 'Ruth Ann' }, 'f1');

		expect((await getFact('f1'))?.name).toBe('Ruth Ann');
		const ops = await db.outbox.toArray();
		expect(ops).toHaveLength(1);
		expect(ops[0]).toMatchObject({ entity: 'fact', action: 'update', entity_id: 'f1' });
		// An update payload carries no journal_id — only the mutable fields.
		expect(ops[0].payload).not.toHaveProperty('journal_id');
	});

	it('saveFact coalesces repeat edits of one fact into one op with the newest payload', async () => {
		await putFact(db, makeFact({ id: 'f1', name: 'Ruth' }));

		await saveFact('journal-1', { kind: 'person', name: 'Ruth A' }, 'f1');
		await saveFact('journal-1', { kind: 'person', name: 'Ruth Ann' }, 'f1');

		const ops = await db.outbox.toArray();
		expect(ops).toHaveLength(1);
		expect(ops[0].payload).toMatchObject({ name: 'Ruth Ann' });
	});

	it('a fact op never coalesces with a prompt op sharing the same entity_id', async () => {
		await putFact(db, makeFact({ id: 'shared', name: 'Ruth' }));
		await enqueue(db, { entity: 'prompt', entity_id: 'shared', action: 'update', payload: {} });

		await saveFact('journal-1', { kind: 'person', name: 'Ruth Ann' }, 'shared');

		const ops = await db.outbox.toArray();
		expect(ops).toHaveLength(2);
		expect(new Set(ops.map((op) => op.entity))).toEqual(new Set(['prompt', 'fact']));
	});

	it('saveFact with nothing reaching the server still mirrors and still queues', async () => {
		const created = await saveFact('journal-1', RUTH);

		expect(created.id).not.toBe('');
		expect((await listFacts('journal-1')).map((fact) => fact.id)).toEqual([created.id]);
		expect(await isPending(db, created.id)).toBe(true);
		expect(syncPush).not.toHaveBeenCalled();
	});

	it('trashFact marks the mirror row deleted and queues a trash op', async () => {
		await putFact(db, makeFact({ id: 'f1' }));

		await trashFact('f1');

		const row = await getFact('f1');
		expect(row?.is_deleted).toBe(1);
		expect(row?.deleted_at).not.toBeNull();
		expect((await db.outbox.toArray())[0]).toMatchObject({ entity: 'fact', action: 'trash' });
	});

	it('restoreFact clears the mirror deletion and queues a restore op', async () => {
		await putFact(db, makeFact({ id: 'f1', deleted_at: '2026-02-02T00:00:00Z' }));

		await restoreFact('f1');

		const row = await getFact('f1');
		expect(row?.is_deleted).toBe(0);
		expect(row?.deleted_at).toBeNull();
		expect((await db.outbox.toArray())[0].action).toBe('restore');
	});

	it('confirmFact flips status to confirmed and queues a confirm op', async () => {
		await putFact(db, makeFact({ id: 'f1', status: 'suggested' }));

		await confirmFact('f1');

		expect((await getFact('f1'))?.status).toBe('confirmed');
		expect((await db.outbox.toArray())[0].action).toBe('confirm');
	});

	it('a write against a fact the mirror never saw is refused, not invented', async () => {
		await expect(trashFact('missing')).rejects.toThrow(/not in the mirror/);
		expect(await db.outbox.count()).toBe(0);
	});

	it('listFacts / listConfirmedFacts read the mirror with no network', async () => {
		await putFact(db, makeFact({ id: 'confirmed', name: 'A', status: 'confirmed' }));
		await putFact(db, makeFact({ id: 'suggested', name: 'B', status: 'suggested' }));

		expect((await listFacts('journal-1')).map((f) => f.id).sort()).toEqual([
			'confirmed',
			'suggested'
		]);
		expect((await listConfirmedFacts('journal-1')).map((f) => f.id)).toEqual(['confirmed']);
		expect(syncPull).not.toHaveBeenCalled();
		expect(syncPush).not.toHaveBeenCalled();
	});
});
