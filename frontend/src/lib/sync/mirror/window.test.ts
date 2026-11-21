import { describe, expect, it } from 'vitest';
import type { EvertoldDb } from '#lib/sync/db.ts';
import {
	applyPull,
	listMirrorEntries,
	markConflictResolved,
	newMirrorEntries,
	offeredPrompt,
	pilePrompts,
	windowAllMirrorEntries,
	windowMirrorEntries
} from '#lib/sync/mirror.ts';
import { makeEntry, makePrompt } from '#lib/sync/test-helpers.ts';
import { page, withFreshDb } from './helpers';

let db: EvertoldDb;
withFreshDb((fresh) => (db = fresh));

/** `count` live entries in journal-1, ids `e00`.., created_at strictly ascending with the index. */
function ladder(count: number): ReturnType<typeof makeEntry>[] {
	return Array.from({ length: count }, (_, i) =>
		makeEntry({
			id: `e${String(i).padStart(2, '0')}`,
			created_at: new Date(Date.UTC(2026, 0, 1, 0, 0, i)).toISOString()
		})
	);
}

describe('windowMirrorEntries', () => {
	it.each([
		{ total: 3, limit: 3, hasMore: false },
		{ total: 4, limit: 3, hasMore: true },
		{ total: 0, limit: 3, hasMore: false }
	])('has_more is $hasMore for $total rows at limit $limit', async ({ total, limit, hasMore }) => {
		await applyPull(db, page({ entries: ladder(total), new_cursor: 1 }));

		const result = await windowMirrorEntries(db, 'journal-1', { limit });

		expect(result.items).toHaveLength(Math.min(total, limit));
		expect(result.has_more).toBe(hasMore);
	});

	it('is the head of listMirrorEntries, including the same-created_at id-desc tiebreak', async () => {
		const tied = '2026-05-01T00:00:00.000Z';
		await applyPull(
			db,
			page({
				entries: [
					makeEntry({ id: 'aaa', created_at: tied }),
					makeEntry({ id: 'zzz', created_at: tied }),
					makeEntry({ id: 'mmm', created_at: tied }),
					makeEntry({ id: 'old', created_at: '2026-04-01T00:00:00Z' })
				],
				new_cursor: 1
			})
		);

		const full = (await listMirrorEntries(db, 'journal-1')).map((row) => row.id);
		const head = (await windowMirrorEntries(db, 'journal-1', { limit: 3 })).items.map(
			(row) => row.id
		);

		expect(full).toEqual(['zzz', 'mmm', 'aaa', 'old']);
		expect(head).toEqual(full.slice(0, 3));
	});

	it('applies the conflict filter before the limit, so a hidden copy takes no slot', async () => {
		// Newest rows are unresolved conflict copies; they must not eat the window or flip has_more.
		await applyPull(
			db,
			page({
				entries: [
					makeEntry({ id: 'live-1', created_at: '2026-01-01T00:00:00Z' }),
					makeEntry({ id: 'live-2', created_at: '2026-01-02T00:00:00Z' }),
					makeEntry({
						id: 'conflict',
						conflict_of_entry_id: 'live-1',
						created_at: '2026-01-09T00:00:00Z'
					})
				],
				new_cursor: 1
			})
		);

		const result = await windowMirrorEntries(db, 'journal-1', { limit: 2 });

		expect(result.items.map((row) => row.id)).toEqual(['live-2', 'live-1']);
		expect(result.has_more).toBe(false);

		await markConflictResolved(db, 'conflict');
		const resolved = await windowMirrorEntries(db, 'journal-1', { limit: 2 });
		expect(resolved.items.map((row) => row.id)).toEqual(['conflict', 'live-2']);
		expect(resolved.has_more).toBe(true);
	});

	it('reads the trash window, not the live list', async () => {
		await applyPull(
			db,
			page({
				entries: [
					makeEntry({ id: 'live' }),
					makeEntry({ id: 'trash-1', deleted_at: '2026-02-02T00:00:00Z' }),
					makeEntry({
						id: 'trash-2',
						deleted_at: '2026-02-02T00:00:00Z',
						created_at: '2026-01-05T00:00:00Z'
					})
				],
				new_cursor: 1
			})
		);

		const result = await windowMirrorEntries(db, 'journal-1', { trashed: true, limit: 1 });

		expect(result.items.map((row) => row.id)).toEqual(['trash-2']);
		expect(result.has_more).toBe(true);
	});

	it.each([0, -1, 1.5, Number.NaN])('rejects limit %s with a RangeError', async (limit) => {
		await expect(windowMirrorEntries(db, 'journal-1', { limit })).rejects.toThrow(RangeError);
	});
});

describe('windowAllMirrorEntries', () => {
	it('applies include before the limit across journals', async () => {
		await applyPull(
			db,
			page({
				entries: [
					makeEntry({ id: 'own-new', journal_id: 'mine', created_at: '2026-03-03T00:00:00Z' }),
					makeEntry({ id: 'own-newer', journal_id: 'mine', created_at: '2026-03-04T00:00:00Z' }),
					makeEntry({ id: 'fam-1', journal_id: 'fam', created_at: '2026-03-01T00:00:00Z' }),
					makeEntry({ id: 'fam-2', journal_id: 'fam', created_at: '2026-03-02T00:00:00Z' })
				],
				new_cursor: 1
			})
		);

		const result = await windowAllMirrorEntries(db, {
			limit: 2,
			include: (row) => row.journal_id === 'fam'
		});

		expect(result.items.map((row) => row.id)).toEqual(['fam-2', 'fam-1']);
		expect(result.has_more).toBe(false);
	});
});

describe('newMirrorEntries', () => {
	it('returns only live, listed rows with rev above the watermark, honouring include', async () => {
		await applyPull(
			db,
			page({
				entries: [
					makeEntry({ id: 'at', rev: 5 }),
					makeEntry({ id: 'above', rev: 6 }),
					makeEntry({ id: 'trashed', rev: 7, deleted_at: '2026-02-02T00:00:00Z' }),
					makeEntry({ id: 'conflict', rev: 8, conflict_of_entry_id: 'at' }),
					makeEntry({ id: 'resolved', rev: 9, conflict_of_entry_id: 'at' }),
					makeEntry({ id: 'other-journal', rev: 10, journal_id: 'journal-2' })
				],
				new_cursor: 1
			})
		);
		await markConflictResolved(db, 'resolved');

		const all = (await newMirrorEntries(db, 5)).map((row) => row.id).sort();
		const filtered = (await newMirrorEntries(db, 5, (row) => row.journal_id === 'journal-1'))
			.map((row) => row.id)
			.sort();

		expect(all).toEqual(['above', 'other-journal', 'resolved']);
		expect(filtered).toEqual(['above', 'resolved']);
	});
});

describe('prompt compound-index reads', () => {
	it('pilePrompts and offeredPrompt exclude deleted rows, other states and other journals', async () => {
		await applyPull(
			db,
			page({
				prompts: [
					makePrompt({ id: 'pile', state: 'pile' }),
					makePrompt({ id: 'snoozed', state: 'snoozed', position: 1 }),
					makePrompt({ id: 'gone', state: 'pile', deleted_at: '2026-02-02T00:00:00Z' }),
					makePrompt({ id: 'answered', state: 'answered' }),
					makePrompt({ id: 'elsewhere', state: 'pile', journal_id: 'journal-2' }),
					makePrompt({ id: 'offered-gone', state: 'offered', deleted_at: '2026-02-02T00:00:00Z' })
				],
				new_cursor: 1
			})
		);

		expect((await pilePrompts(db, 'journal-1')).map((row) => row.id)).toEqual(['pile', 'snoozed']);
		expect(await offeredPrompt(db, 'journal-1')).toBeUndefined();
	});
});
