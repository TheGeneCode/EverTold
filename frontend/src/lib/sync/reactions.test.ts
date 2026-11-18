import { beforeEach, describe, expect, it, vi } from 'vitest';
import { db } from '#lib/sync/db.ts';
import { putReaction } from '#lib/sync/mirror.ts';
import {
	listAllReactions,
	listEntryReactions,
	myEmoji,
	toggleReaction
} from '#lib/sync/reactions.ts';
import { makeReaction } from '#lib/sync/test-helpers.ts';

// Same contract as prompts.test.ts's facade tests: mirror + outbox, then *ask* the engine to
// sync, so these assertions are about the queue rather than a race with it.
vi.mock('#lib/sync/engine.ts', () => ({ engine: { syncNow: vi.fn(() => Promise.resolve()) } }));
vi.mock('#lib/sync/api.ts', () => ({ syncPull: vi.fn(), syncPush: vi.fn() }));

describe('mirror-first reaction facade', () => {
	beforeEach(async () => {
		vi.clearAllMocks();
		await db.reactions.clear();
		await db.outbox.clear();
		await db.meta.clear();
	});

	it('toggleReaction mints a live row and queues on:true', async () => {
		const row = await toggleReaction('entry-1', 'person-1', '❤️');

		expect(row.is_deleted).toBe(0);
		const ops = await db.outbox.toArray();
		expect(ops).toHaveLength(1);
		expect(ops[0]).toMatchObject({ entity: 'reaction', action: 'set', entity_id: row.id });
		expect(ops[0].payload).toEqual({ entry_id: 'entry-1', emoji: '❤️', on: true });
	});

	it('toggleReaction twice returns to not-reacted', async () => {
		const first = await toggleReaction('entry-1', 'person-1', '❤️');
		const second = await toggleReaction('entry-1', 'person-1', '❤️');

		expect(second.is_deleted).toBe(1);
		expect(second.id).toBe(first.id);
		const ops = await db.outbox.toArray();
		expect(ops).toHaveLength(1);
		expect(ops[0].payload).toEqual({ entry_id: 'entry-1', emoji: '❤️', on: false });
	});

	it('toggleReaction three times coalesces to on', async () => {
		await toggleReaction('entry-1', 'person-1', '❤️');
		await toggleReaction('entry-1', 'person-1', '❤️');
		const third = await toggleReaction('entry-1', 'person-1', '❤️');

		expect(third.is_deleted).toBe(0);
		const ops = await db.outbox.toArray();
		expect(ops).toHaveLength(1);
		expect(ops[0].payload).toEqual({ entry_id: 'entry-1', emoji: '❤️', on: true });
	});

	it('toggleReaction reuses the row id across toggles', async () => {
		const first = await toggleReaction('entry-1', 'person-1', '❤️');
		const second = await toggleReaction('entry-1', 'person-1', '❤️');
		const third = await toggleReaction('entry-1', 'person-1', '❤️');
		const fourth = await toggleReaction('entry-1', 'person-1', '❤️');

		expect(new Set([first.id, second.id, third.id, fourth.id]).size).toBe(1);
	});

	it('toggleReaction keeps distinct emoji apart', async () => {
		const heart = await toggleReaction('entry-1', 'person-1', '❤️');
		const hug = await toggleReaction('entry-1', 'person-1', '🫂');

		expect(heart.id).not.toBe(hug.id);
		const ops = await db.outbox.toArray();
		expect(ops).toHaveLength(2);
		expect(new Set(ops.map((op) => op.entity_id)).size).toBe(2);
	});

	it('toggleReaction does not coalesce across entries', async () => {
		await toggleReaction('entry-1', 'person-1', '❤️');
		await toggleReaction('entry-2', 'person-1', '❤️');

		const ops = await db.outbox.toArray();
		expect(ops).toHaveLength(2);
	});

	it("myEmoji lists only this person's live emoji", async () => {
		await putReaction(db, makeReaction({ id: 'mine', person_id: 'person-1', emoji: '❤️' }));
		await putReaction(db, makeReaction({ id: 'theirs', person_id: 'person-2', emoji: '🫂' }));
		await putReaction(
			db,
			makeReaction({
				id: 'mine-tombstoned',
				person_id: 'person-1',
				emoji: '😂',
				deleted_at: '2026-01-02T00:00:00Z'
			})
		);

		expect(await myEmoji('entry-1', 'person-1')).toEqual(['❤️']);
	});

	it('listEntryReactions and listAllReactions read the mirror', async () => {
		await putReaction(db, makeReaction({ id: 'a', entry_id: 'entry-1' }));
		await putReaction(db, makeReaction({ id: 'b', entry_id: 'entry-2' }));

		expect((await listEntryReactions('entry-1')).map((row) => row.id)).toEqual(['a']);
		expect((await listAllReactions()).map((row) => row.id).sort()).toEqual(['a', 'b']);
	});

	/**
	 * `toggleReaction` reads `reactionFor` (a plain Dexie query, not wrapped in a transaction)
	 * and only *then* writes. Two overlapping calls for the same triple — a genuine double-tap,
	 * or a tap racing the syncNow the previous tap fired — can both observe `existing ===
	 * undefined` before either write lands. Documenting current behaviour: this either mints
	 * one row and queues one op (the read of the second call happened to land after the first's
	 * write) or mints two ids for one triple and queues two uncoalesced ops. The latter is
	 * exactly the shape of the server-side race already confirmed in
	 * `backend/tests/test_sync_reactions.py`
	 * (`test_set_reaction_concurrent_new_triple_can_violate_the_unique_index`): two devices'
	 * inserts for the same triple, here reached from one device via two overlapping calls
	 * instead of two devices.
	 */
	it('concurrent toggleReaction calls for the same triple can race past each other', async () => {
		const [first, second] = await Promise.all([
			toggleReaction('entry-1', 'person-1', '❤️'),
			toggleReaction('entry-1', 'person-1', '❤️')
		]);

		const liveRows = (await db.reactions.toArray()).filter((row) => row.is_deleted === 0);
		const ops = await db.outbox.toArray();
		if (first.id === second.id) {
			// The race did not fire this run: one row, one queued op.
			expect(liveRows).toHaveLength(1);
			expect(ops).toHaveLength(1);
		} else {
			// The race fired: two ids minted for the same triple, two uncoalesced outbox ops —
			// the client-side counterpart of the server's confirmed unique-index race.
			expect(liveRows).toHaveLength(2);
			expect(ops).toHaveLength(2);
			expect(new Set(ops.map((op) => op.entity_id)).size).toBe(2);
		}
	});

	/**
	 * Pins the contract risk area #1 in the phase-4 handoff asks to confirm: the reuse branch
	 * spreads `...existing` and only touches `updated_at`/`deleted_at`/`is_deleted`, so a
	 * `label`/`person_display_name`/`rev` a previous server ack filled in survives an offline
	 * re-toggle untouched, even though this device could not have derived that label itself.
	 */
	it('toggleReaction keeps a server-filled label/rev when re-toggled offline', async () => {
		await putReaction(
			db,
			makeReaction({
				id: 'reaction-1',
				entry_id: 'entry-1',
				person_id: 'person-1',
				emoji: '❤️',
				label: 'a heart',
				person_display_name: 'Mary',
				rev: 4,
				deleted_at: null
			})
		);

		const untoggled = await toggleReaction('entry-1', 'person-1', '❤️');

		expect(untoggled.id).toBe('reaction-1');
		expect(untoggled.is_deleted).toBe(1);
		expect(untoggled.label).toBe('a heart');
		expect(untoggled.person_display_name).toBe('Mary');
		expect(untoggled.rev).toBe(4);
	});
});
