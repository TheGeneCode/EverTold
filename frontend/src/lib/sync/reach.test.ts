import { afterEach, describe, expect, it, vi } from 'vitest';
import { AUTH_KEY, CURSOR_KEY, REACHABLE_JOURNALS_KEY, type EvertoldDb } from '#lib/sync/db.ts';
import { toMirrorEntry, toMirrorPrompt, toMirrorReaction } from '#lib/sync/db.ts';
import { applyPull, readCursor } from '#lib/sync/mirror.ts';
import { page, withFreshDb } from '#lib/sync/mirror/helpers.ts';
import { enqueue } from '#lib/sync/outbox.ts';
import { readResyncSeen, recordResyncSeen, resetCursor } from '#lib/sync/reach.ts';
import { makeEntry, makePrompt, makeReaction } from '#lib/sync/test-helpers.ts';

let db: EvertoldDb;
withFreshDb((fresh) => (db = fresh));

afterEach(() => vi.restoreAllMocks());

/** J1 + J2 mirror: entry per journal, a reaction and a foreign prompt in J2. */
async function seed(opts: { me?: string | null; stored?: string[] } = {}): Promise<void> {
	await db.entries.bulkPut([
		toMirrorEntry(makeEntry({ id: 'E1', journal_id: 'J1' })),
		toMirrorEntry(makeEntry({ id: 'E2', journal_id: 'J2' }))
	]);
	await db.reactions.put(toMirrorReaction(makeReaction({ id: 'R2', entry_id: 'E2' })));
	await db.prompts.bulkPut([
		toMirrorPrompt(makePrompt({ id: 'P2', journal_id: 'J2', author_person_id: 'other' })),
		toMirrorPrompt(makePrompt({ id: 'P2mine', journal_id: 'J2', author_person_id: 'me' }))
	]);
	if (opts.me !== null) {
		await db.meta.put({ key: AUTH_KEY, value: { person_id: opts.me ?? 'me' } });
	}
	await db.meta.put({ key: REACHABLE_JOURNALS_KEY, value: opts.stored ?? ['J1', 'J2'] });
}

const ids = async (table: 'entries' | 'prompts' | 'reactions'): Promise<string[]> =>
	((await db[table].toCollection().primaryKeys()) as string[]).sort();

describe('pruneUnreachable via applyPull', () => {
	it("prunes entries, their reactions and others' prompts from a journal that left journal_ids", async () => {
		await seed();
		await applyPull(db, page({ journal_ids: ['J1'], new_cursor: 5 }));

		expect(await ids('entries')).toEqual(['E1']);
		expect(await ids('reactions')).toEqual([]);
		expect(await ids('prompts')).toEqual(['P2mine']);
		expect((await db.meta.get(REACHABLE_JOURNALS_KEY))?.value).toEqual(['J1']);
		expect(await readCursor(db)).toBe(5);
	});

	it('keeps my own asks in an unreachable journal', async () => {
		await seed();
		await applyPull(db, page({ journal_ids: ['J1'], new_cursor: 1 }));
		expect(await db.prompts.get('P2mine')).toBeDefined();
	});

	it('never prunes a row with a pending outbox op', async () => {
		await seed();
		await enqueue(db, { entity_id: 'E2', action: 'update', payload: { body: 'x' }, base_rev: 1 });
		await applyPull(db, page({ journal_ids: ['J1'], new_cursor: 1 }));

		expect(await ids('entries')).toEqual(['E1', 'E2']);
		expect(await db.prompts.get('P2')).toBeUndefined();
	});

	it('skips prompt pruning when no identity is cached', async () => {
		await seed({ me: null });
		await applyPull(db, page({ journal_ids: ['J1'], new_cursor: 1 }));

		expect(await ids('entries')).toEqual(['E1']);
		expect(await ids('prompts')).toEqual(['P2', 'P2mine']);
	});

	it('empty journal_ids prunes every entry', async () => {
		await seed();
		await applyPull(db, page({ journal_ids: [], new_cursor: 1 }));
		expect(await ids('entries')).toEqual([]);
	});

	it('unchanged journal_ids does no work', async () => {
		await seed({ stored: ['J1'] });
		const where = vi.spyOn(db.entries, 'where');
		await applyPull(db, page({ journal_ids: ['J1'], new_cursor: 1 }));

		expect(where).not.toHaveBeenCalled();
		expect(await ids('entries')).toEqual(['E1', 'E2']);
	});

	it('page without journal_ids prunes nothing', async () => {
		await seed();
		await applyPull(db, page({ new_cursor: 1 }));
		expect(await ids('entries')).toEqual(['E1', 'E2']);
	});

	it('stale page neither applies nor prunes', async () => {
		await seed();
		await db.meta.put({ key: CURSOR_KEY, value: 10 });
		await applyPull(db, page({ journal_ids: [], new_cursor: 3 }));

		expect(await ids('entries')).toEqual(['E1', 'E2']);
		expect(await readCursor(db)).toBe(10);
	});
});

describe('cursor and resync marker', () => {
	it('resetCursor moves the cursor back to 0', async () => {
		await db.meta.put({ key: CURSOR_KEY, value: 40 });
		await resetCursor(db);
		expect(await readCursor(db)).toBe(0);
	});

	it('a normal page never lowers the stored resync marker', async () => {
		await recordResyncSeen(db, 9, { monotonic: false });
		await recordResyncSeen(db, 4, { monotonic: true });
		expect(await readResyncSeen(db)).toBe(9);
		await recordResyncSeen(db, 12, { monotonic: true });
		expect(await readResyncSeen(db)).toBe(12);
	});
});
