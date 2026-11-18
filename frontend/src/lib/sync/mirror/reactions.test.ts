import { describe, expect, it } from 'vitest';
import type { EvertoldDb } from '#lib/sync/db.ts';
import {
	applyPull,
	entryReactions,
	listAllMirrorReactions,
	putReaction,
	reactionFor,
	readCursor
} from '#lib/sync/mirror.ts';
import { makeReaction } from '#lib/sync/test-helpers.ts';
import { page, withFreshDb } from './helpers';

let db: EvertoldDb;
withFreshDb((fresh) => (db = fresh));

describe('reactions in the mirror', () => {
	it('applyPull stores reactions', async () => {
		await applyPull(db, page({ reactions: [makeReaction({ id: 'r1' })], new_cursor: 1 }));

		const row = await db.reactions.get('r1');
		expect(row?.is_deleted).toBe(0);
	});

	it('applyPull drops tombstoned reactions', async () => {
		await applyPull(db, page({ reactions: [makeReaction({ id: 'r1' })], new_cursor: 1 }));

		await applyPull(db, page({ reaction_tombstones: [{ id: 'r1', rev: 2 }], new_cursor: 2 }));

		expect(await db.reactions.get('r1')).toBeUndefined();
	});

	it('applyPull is atomic across four stores', async () => {
		await applyPull(db, page({ reactions: [makeReaction({ id: 'r1' })], new_cursor: 3 }));
		const malformed = { ...makeReaction({ id: 'r2' }), id: undefined } as unknown as ReturnType<
			typeof makeReaction
		>;

		await expect(applyPull(db, page({ reactions: [malformed], new_cursor: 9 }))).rejects.toThrow();

		expect(await readCursor(db)).toBe(3);
		expect(await db.reactions.count()).toBe(1);
	});

	it('applyPull ignores a stale page', async () => {
		await applyPull(db, page({ reactions: [makeReaction({ id: 'r1' })], new_cursor: 9 }));
		await applyPull(db, page({ reaction_tombstones: [{ id: 'r1', rev: 1 }], new_cursor: 3 }));

		expect(await db.reactions.get('r1')).toBeDefined();
		expect(await readCursor(db)).toBe(9);
	});

	it('entryReactions returns live rows oldest first', async () => {
		await applyPull(
			db,
			page({
				reactions: [
					makeReaction({ id: 'newer', created_at: '2026-01-02T00:00:00Z' }),
					makeReaction({ id: 'older', created_at: '2026-01-01T00:00:00Z' }),
					makeReaction({
						id: 'tombstoned',
						deleted_at: '2026-01-03T00:00:00Z'
					})
				],
				new_cursor: 1
			})
		);

		const rows = await entryReactions(db, 'entry-1');
		expect(rows.map((row) => row.id)).toEqual(['older', 'newer']);
	});

	it('reactionFor finds a tombstoned row', async () => {
		await applyPull(
			db,
			page({
				reactions: [makeReaction({ id: 'r1', deleted_at: '2026-01-02T00:00:00Z' })],
				new_cursor: 1
			})
		);

		const row = await reactionFor(db, 'entry-1', 'person-1', '❤️');
		expect(row?.id).toBe('r1');
	});

	it('reactionFor returns undefined when no row exists for the triple', async () => {
		expect(await reactionFor(db, 'entry-1', 'person-1', '❤️')).toBeUndefined();
	});

	it('entryReactions returns an empty array for an entry with no reactions', async () => {
		await applyPull(db, page({ reactions: [makeReaction({ id: 'r1' })], new_cursor: 1 }));

		expect(await entryReactions(db, 'entry-with-no-reactions')).toEqual([]);
	});

	it('entryReactions returns an empty array when every row is tombstoned', async () => {
		await applyPull(
			db,
			page({
				reactions: [makeReaction({ id: 'r1', deleted_at: '2026-01-03T00:00:00Z' })],
				new_cursor: 1
			})
		);

		expect(await entryReactions(db, 'entry-1')).toEqual([]);
	});

	it('listAllMirrorReactions returns an empty array on an empty mirror', async () => {
		expect(await listAllMirrorReactions(db)).toEqual([]);
	});

	/**
	 * The compound `[entry_id+person_id+emoji]` index is not declared `&unique` (db.ts's own
	 * comment notes this), so nothing at the Dexie layer stops two live rows from existing for
	 * one triple. This can happen for real: a pulled page (bulkPut by id) lands while a local
	 * optimistic row for the same triple is still awaiting its ack — `applyPull` and
	 * `putReaction`/`dropReaction` never check each other. Documenting current behaviour, not
	 * asserting it is correct: `reactionFor`'s `.first()` picks one arbitrarily, and
	 * `entryReactions` — what the entry's reaction bar renders from — shows both, i.e. the same
	 * person appears to have reacted with the same emoji twice.
	 */
	it('two live rows for the same triple both surface — the compound index is not enforced client-side', async () => {
		await putReaction(db, makeReaction({ id: 'optimistic-local' }));
		await putReaction(db, makeReaction({ id: 'server-pulled' }));

		const rows = await entryReactions(db, 'entry-1');
		expect(rows.map((row) => row.id).sort()).toEqual(['optimistic-local', 'server-pulled']);
	});
});
