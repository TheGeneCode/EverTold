import { describe, expect, it } from 'vitest';
import type { EvertoldDb } from '#lib/sync/db.ts';
import { applyPull, confirmedFacts, listMirrorFacts, readCursor } from '#lib/sync/mirror.ts';
import { makeEntry, makeFact } from '#lib/sync/test-helpers.ts';
import { page, withFreshDb } from './helpers';

let db: EvertoldDb;
withFreshDb((fresh) => (db = fresh));

describe('facts in the mirror', () => {
	it('writes facts and advances the cursor', async () => {
		await applyPull(
			db,
			page({ facts: [makeFact({ id: 'f1' }), makeFact({ id: 'f2' })], new_cursor: 4 })
		);

		expect(await db.facts.count()).toBe(2);
		expect(await readCursor(db)).toBe(4);
	});

	it('deletes tombstoned facts', async () => {
		await applyPull(db, page({ facts: [makeFact({ id: 'f1' })], new_cursor: 1 }));

		await applyPull(db, page({ fact_tombstones: [{ id: 'f1', rev: 2 }], new_cursor: 2 }));

		expect(await db.facts.get('f1')).toBeUndefined();
	});

	it('drops a stale page without touching facts', async () => {
		await applyPull(db, page({ facts: [makeFact({ id: 'f1' })], new_cursor: 9 }));
		// A slower, stale pull landing after a newer one: its tombstone must not erase a row
		// the newer page confirmed as live.
		await applyPull(db, page({ fact_tombstones: [{ id: 'f1', rev: 1 }], new_cursor: 3 }));

		expect(await db.facts.get('f1')).toBeDefined();
		expect(await readCursor(db)).toBe(9);
	});

	it('a malformed fact row rolls back the whole page', async () => {
		await applyPull(db, page({ facts: [makeFact({ id: 'f1' })], new_cursor: 3 }));
		const malformed = { ...makeFact({ id: 'bad' }), id: undefined } as unknown as ReturnType<
			typeof makeFact
		>;

		await expect(
			applyPull(db, page({ entries: [makeEntry({ id: 'e2' })], facts: [malformed], new_cursor: 9 }))
		).rejects.toThrow();

		expect(await readCursor(db)).toBe(3);
		expect(await db.entries.get('e2')).toBeUndefined();
		expect(await db.facts.count()).toBe(1);
	});

	it('listMirrorFacts orders role holders first, then relation, then name', async () => {
		await applyPull(
			db,
			page({
				facts: [
					makeFact({ id: 'sib-b', relation: 'sibling', name: 'Bob' }),
					makeFact({ id: 'sib-a', relation: 'sibling', name: 'Ann' }),
					makeFact({ id: 'self', role: 'self', name: 'Nan' }),
					makeFact({ id: 'child', relation: 'child', name: 'Zoe' }),
					makeFact({ id: 'trashed', name: 'gone', deleted_at: '2026-02-02T00:00:00Z' })
				],
				new_cursor: 1
			})
		);

		const rows = await listMirrorFacts(db, 'journal-1');
		expect(rows.map((row) => row.id)).toEqual(['self', 'child', 'sib-a', 'sib-b']);
	});

	it('confirmedFacts excludes suggestions and tombstones', async () => {
		await applyPull(
			db,
			page({
				facts: [
					makeFact({ id: 'confirmed', name: 'A', status: 'confirmed' }),
					makeFact({ id: 'suggested', name: 'B', status: 'suggested' }),
					makeFact({ id: 'deleted', name: 'C', deleted_at: '2026-02-02T00:00:00Z' })
				],
				new_cursor: 1
			})
		);

		const rows = await confirmedFacts(db, 'journal-1');
		expect(rows.map((row) => row.id)).toEqual(['confirmed']);
	});

	it('excludes facts belonging to a different journal', async () => {
		await applyPull(
			db,
			page({ facts: [makeFact({ id: 'other', journal_id: 'journal-2' })], new_cursor: 1 })
		);

		expect(await listMirrorFacts(db, 'journal-1')).toEqual([]);
	});
});
