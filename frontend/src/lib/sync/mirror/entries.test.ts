import { beforeEach, describe, expect, it } from 'vitest';
import type { Entry } from '#lib/api/entries.ts';
import { type EvertoldDb, toMirrorEntry } from '#lib/sync/db.ts';
import {
	applyPull,
	entriesInTellingGroup,
	getMirrorEntry,
	listAllMirrorEntries,
	listConflicts,
	listMirrorEntries,
	markConflictResolved
} from '#lib/sync/mirror.ts';
import { makeEntry } from '#lib/sync/test-helpers.ts';
import { page, withFreshDb } from './helpers';

let db: EvertoldDb;
withFreshDb((fresh) => (db = fresh));

describe('toMirrorEntry', () => {
	it('treats a missing deleted_at as deleted (documented limitation -- the wire type guarantees this cannot happen)', () => {
		const malformed = { ...makeEntry(), deleted_at: undefined } as unknown as Entry;

		expect(toMirrorEntry(malformed).is_deleted).toBe(1);
	});
});

describe('getMirrorEntry', () => {
	it('returns undefined for an id that was never pulled', async () => {
		expect(await getMirrorEntry(db, 'nope')).toBeUndefined();
	});

	it('returns the row for an id that exists', async () => {
		await applyPull(db, page({ entries: [makeEntry({ id: 'a' })], new_cursor: 1 }));

		expect((await getMirrorEntry(db, 'a'))?.id).toBe('a');
	});
});

describe('listMirrorEntries', () => {
	const live = makeEntry({ id: 'live', created_at: '2026-02-01T00:00:00Z' });
	const trashed = makeEntry({ id: 'trashed', deleted_at: '2026-02-02T00:00:00Z' });
	const conflict = makeEntry({ id: 'conflict', conflict_of_entry_id: 'live' });

	beforeEach(async () => {
		await applyPull(db, page({ entries: [live, trashed, conflict], new_cursor: 1 }));
	});

	it('excludes trashed and conflict rows', async () => {
		const rows = await listMirrorEntries(db, 'journal-1');
		expect(rows.map((row) => row.id)).toEqual(['live']);
	});

	it('returns only the trash when trashed is true', async () => {
		const rows = await listMirrorEntries(db, 'journal-1', { trashed: true });
		expect(rows.map((row) => row.id)).toEqual(['trashed']);
	});

	it('orders newest-written first', async () => {
		await applyPull(
			db,
			page({
				entries: [
					makeEntry({ id: 'oldest', created_at: '2026-01-01T00:00:00Z' }),
					makeEntry({ id: 'newest', created_at: '2026-03-01T00:00:00Z' }),
					makeEntry({ id: 'middle', created_at: '2026-02-15T00:00:00Z' })
				],
				new_cursor: 2
			})
		);

		const rows = await listMirrorEntries(db, 'journal-1');
		expect(rows.map((row) => row.id)).toEqual(['newest', 'middle', 'live', 'oldest']);
	});

	it('excludes entries belonging to a different journal', async () => {
		await applyPull(
			db,
			page({ entries: [makeEntry({ id: 'other', journal_id: 'journal-2' })], new_cursor: 2 })
		);

		const rows = await listMirrorEntries(db, 'journal-1');
		expect(rows.map((row) => row.id)).toEqual(['live']);
	});

	it('returns an empty array for a journal with no entries', async () => {
		expect(await listMirrorEntries(db, 'no-such-journal')).toEqual([]);
	});
});

describe('listAllMirrorEntries', () => {
	it('is empty for an empty mirror', async () => {
		expect(await listAllMirrorEntries(db)).toEqual([]);
	});

	it('spans every journal the device has pulled, not just one', async () => {
		await applyPull(
			db,
			page({
				entries: [
					makeEntry({ id: 'a', journal_id: 'journal-1' }),
					makeEntry({ id: 'b', journal_id: 'journal-2' })
				],
				new_cursor: 1
			})
		);

		const rows = await listAllMirrorEntries(db);
		expect(rows.map((row) => row.id).sort()).toEqual(['a', 'b']);
	});

	it('orders newest-written first across journals, with an id tiebreak', async () => {
		const tied = '2026-05-01T00:00:00.000Z';
		await applyPull(
			db,
			page({
				entries: [
					makeEntry({ id: 'aaa', journal_id: 'journal-1', created_at: tied }),
					makeEntry({ id: 'zzz', journal_id: 'journal-2', created_at: tied }),
					makeEntry({
						id: 'older',
						journal_id: 'journal-2',
						created_at: '2026-04-01T00:00:00Z'
					})
				],
				new_cursor: 1
			})
		);

		const rows = await listAllMirrorEntries(db);
		expect(rows.map((row) => row.id)).toEqual(['zzz', 'aaa', 'older']);
	});

	it('excludes soft-deleted rows regardless of which journal they belong to', async () => {
		await applyPull(
			db,
			page({
				entries: [
					makeEntry({ id: 'live', journal_id: 'journal-1' }),
					makeEntry({
						id: 'trashed',
						journal_id: 'journal-2',
						deleted_at: '2026-02-02T00:00:00Z'
					})
				],
				new_cursor: 1
			})
		);

		expect((await listAllMirrorEntries(db)).map((row) => row.id)).toEqual(['live']);
	});

	it('excludes an unresolved conflict copy but includes one this device has resolved', async () => {
		await applyPull(
			db,
			page({
				entries: [
					makeEntry({ id: 'live', journal_id: 'journal-1' }),
					makeEntry({
						id: 'unresolved-conflict',
						journal_id: 'journal-1',
						conflict_of_entry_id: 'live'
					}),
					makeEntry({
						id: 'resolved-conflict',
						journal_id: 'journal-2',
						conflict_of_entry_id: 'live'
					})
				],
				new_cursor: 1
			})
		);
		await markConflictResolved(db, 'resolved-conflict');

		const ids = (await listAllMirrorEntries(db)).map((row) => row.id);
		expect(ids).toContain('live');
		expect(ids).toContain('resolved-conflict');
		expect(ids).not.toContain('unresolved-conflict');
	});

	it('does not filter by status — a mirrored draft still counts, unlike feedItems', async () => {
		// Belt-and-braces lives in `viewer/feed.ts`'s `feedItems`, not here: this function's own
		// contract is "live rows", not "published rows". A person who both writes and views
		// mirrors their own drafts, and this is the query their feed's `highestRev` reads from.
		await applyPull(
			db,
			page({
				entries: [makeEntry({ id: 'draft', journal_id: 'journal-1', status: 'draft' })],
				new_cursor: 1
			})
		);

		expect((await listAllMirrorEntries(db)).map((row) => row.id)).toEqual(['draft']);
	});
});

describe('listConflicts', () => {
	it('returns only conflict copies, newest first', async () => {
		await applyPull(
			db,
			page({
				entries: [
					makeEntry({ id: 'live' }),
					makeEntry({
						id: 'older-conflict',
						conflict_of_entry_id: 'live',
						created_at: '2026-01-05T00:00:00Z'
					}),
					makeEntry({
						id: 'newer-conflict',
						conflict_of_entry_id: 'live',
						created_at: '2026-01-09T00:00:00Z'
					})
				],
				new_cursor: 1
			})
		);

		const rows = await listConflicts(db, 'journal-1');
		expect(rows.map((row) => row.id)).toEqual(['newer-conflict', 'older-conflict']);
	});

	it('returns an empty array when there are no conflict copies', async () => {
		await applyPull(db, page({ entries: [makeEntry({ id: 'live' })], new_cursor: 1 }));

		expect(await listConflicts(db, 'journal-1')).toEqual([]);
	});
});

describe('entriesInTellingGroup', () => {
	it('returns only the rows of that group, via the index', async () => {
		await applyPull(
			db,
			page({
				entries: [
					makeEntry({ id: 'a', telling_group_id: 'g' }),
					makeEntry({ id: 'b', telling_group_id: 'g' }),
					makeEntry({ id: 'c', telling_group_id: 'h' }),
					makeEntry({ id: 'd', telling_group_id: null })
				],
				new_cursor: 1
			})
		);

		const rows = await entriesInTellingGroup(db, 'g');

		expect(rows.map((row) => row.id).sort()).toEqual(['a', 'b']);
	});
});
