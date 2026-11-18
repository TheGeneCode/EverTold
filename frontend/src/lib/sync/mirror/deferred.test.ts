import { describe, expect, it } from 'vitest';
import type { EvertoldDb } from '#lib/sync/db.ts';
import {
	applyPull,
	flushDeferredPulls,
	putEntry,
	putFact,
	putPrompt,
	putReaction,
	readCursor
} from '#lib/sync/mirror.ts';
import { ack, enqueue } from '#lib/sync/outbox.ts';
import { makeEntry, makeFact, makePrompt, makeReaction } from '#lib/sync/test-helpers.ts';
import { page, withFreshDb } from './helpers';

let db: EvertoldDb;
withFreshDb((fresh) => (db = fresh));

/**
 * A pull landing between a local write and its push ack must never overwrite that write with
 * the server's pre-push snapshot (CLAUDE.md: "a local unsynced draft must never be silently
 * lost"; docs/BACKLOG.md #18). These pin `applyPull`'s parking behaviour and
 * `flushDeferredPulls`'s promotion of a parked row once the local op settles.
 */
describe('applyPull with a pending local write', () => {
	it('parks a pulled update for an id with an unacked local write', async () => {
		await putEntry(db, makeEntry({ id: 'a', body: 'fresh local body' }));
		await enqueue(db, { entity_id: 'a', action: 'update', payload: {} });

		await applyPull(
			db,
			page({ entries: [makeEntry({ id: 'a', body: 'stale server body' })], new_cursor: 1 })
		);

		expect((await db.entries.get('a'))?.body).toBe('fresh local body');
		expect(await readCursor(db)).toBe(1);
		expect((await db.deferredPulls.get('entry:a'))?.row).toMatchObject({
			id: 'a',
			body: 'stale server body'
		});
	});

	it('parks a pulled tombstone for an id with an unacked local write', async () => {
		await putEntry(db, makeEntry({ id: 'a', body: 'fresh local body' }));
		await enqueue(db, { entity_id: 'a', action: 'update', payload: {} });

		await applyPull(db, page({ entry_tombstones: [{ id: 'a', rev: 1 }], new_cursor: 1 }));

		expect((await db.entries.get('a'))?.body).toBe('fresh local body');
		expect((await db.deferredPulls.get('entry:a'))?.kind).toBe('tombstone');
	});

	it('still applies a pulled row for an id with no pending op', async () => {
		await applyPull(db, page({ entries: [makeEntry({ id: 'a' })], new_cursor: 1 }));

		expect(await db.entries.get('a')).toBeDefined();
		expect(await db.deferredPulls.count()).toBe(0);
	});

	it('resolves same-page tombstone-wins even when the id is deferred', async () => {
		await enqueue(db, { entity_id: 'a', action: 'update', payload: {} });

		await applyPull(
			db,
			page({
				entries: [makeEntry({ id: 'a' })],
				entry_tombstones: [{ id: 'a', rev: 1 }],
				new_cursor: 1
			})
		);

		expect((await db.deferredPulls.get('entry:a'))?.kind).toBe('tombstone');
	});

	it('parks the sibling prompt shape from the item-18 repro trace', async () => {
		await putPrompt(db, makePrompt({ id: 'p1', state: 'offered' }));
		await enqueue(db, { entity: 'prompt', entity_id: 'p1', action: 'skip', payload: {} });

		await applyPull(db, page({ prompt_tombstones: [{ id: 'p1', rev: 1 }], new_cursor: 1 }));

		expect((await db.prompts.get('p1'))?.state).toBe('offered');
	});

	it('flushDeferredPulls promotes a parked put once its local op is acked', async () => {
		await putEntry(db, makeEntry({ id: 'a', body: 'local' }));
		const op = await enqueue(db, { entity_id: 'a', action: 'update', payload: {} });
		await applyPull(db, page({ entries: [makeEntry({ id: 'a', body: 'server' })], new_cursor: 1 }));

		await ack(db, [op.op_id]);
		await flushDeferredPulls(db, ['a']);

		expect((await db.entries.get('a'))?.body).toBe('server');
		expect(await db.deferredPulls.get('entry:a')).toBeUndefined();
	});

	it('leaves a row parked when a fresh local write coalesced in after the ack', async () => {
		await putEntry(db, makeEntry({ id: 'a', body: 'local' }));
		const op = await enqueue(db, { entity_id: 'a', action: 'update', payload: {} });
		await applyPull(db, page({ entries: [makeEntry({ id: 'a', body: 'server' })], new_cursor: 1 }));
		await ack(db, [op.op_id]);

		// A second local write coalesced in before the flush ran.
		await enqueue(db, { entity_id: 'a', action: 'update', payload: { body: 'newer local' } });
		await flushDeferredPulls(db, ['a']);

		expect((await db.entries.get('a'))?.body).toBe('local');
		expect(await db.deferredPulls.get('entry:a')).toBeDefined();
	});

	// `applyDeferredRow`'s dispatch is a hand-written switch, one case per entity, each calling
	// its own `toMirror*`/table pair. Only 'entry' and 'prompt' are exercised above (handoff
	// risk area #3); a copy-paste mistake in the 'fact' or 'reaction' case -- e.g. wiring fact's
	// case to `toMirrorReaction` -- would not surface anywhere else, since `applyEntityPage`'s
	// own tests never call `flushDeferredPulls`.
	it('promotes a parked fact put through flushDeferredPulls', async () => {
		await putFact(db, makeFact({ id: 'f1', name: 'local name' }));
		const op = await enqueue(db, {
			entity: 'fact',
			entity_id: 'f1',
			action: 'update',
			payload: {}
		});
		await applyPull(
			db,
			page({ facts: [makeFact({ id: 'f1', name: 'server name' })], new_cursor: 1 })
		);

		await ack(db, [op.op_id]);
		await flushDeferredPulls(db, ['f1']);

		expect((await db.facts.get('f1'))?.name).toBe('server name');
		expect(await db.deferredPulls.get('fact:f1')).toBeUndefined();
	});

	it('promotes a parked reaction put through flushDeferredPulls', async () => {
		await putReaction(db, makeReaction({ id: 'r1', emoji: '❤️' }));
		const op = await enqueue(db, {
			entity: 'reaction',
			entity_id: 'r1',
			action: 'update',
			payload: {}
		});
		await applyPull(
			db,
			page({ reactions: [makeReaction({ id: 'r1', emoji: '😂' })], new_cursor: 1 })
		);

		await ack(db, [op.op_id]);
		await flushDeferredPulls(db, ['r1']);

		expect((await db.reactions.get('r1'))?.emoji).toBe('😂');
		expect(await db.deferredPulls.get('reaction:r1')).toBeUndefined();
	});
});
