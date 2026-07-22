import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import type { Entry } from '$lib/api/entries';
import { type EvertoldDb, toMirrorEntry } from '$lib/sync/db';
import {
	applyPull,
	getMirrorEntry,
	listConflicts,
	listMirrorEntries,
	type PullResponse,
	readCursor,
	wipeMirror
} from '$lib/sync/mirror';
import { enqueue, pendingCount } from '$lib/sync/outbox';
import { freshDb, makeEntry } from '$lib/sync/test-helpers';

/**
 * The mirror is disposable, but only as long as the cursor never runs ahead of the rows it
 * claims to cover: a gap there means the server stops resending entries the device never
 * stored, and a memory disappears with no error anywhere. Hence the atomicity test.
 */

let db: EvertoldDb;

beforeEach(() => {
	db = freshDb();
});

afterEach(async () => {
	await db.delete();
});

function page(overrides: Partial<PullResponse> = {}): PullResponse {
	return { entries: [], tombstones: [], new_cursor: 0, has_more: false, ...overrides };
}

describe('applyPull', () => {
	it('upserts entries and advances the cursor', async () => {
		await applyPull(
			db,
			page({
				entries: [makeEntry({ id: 'a' }), makeEntry({ id: 'b' })],
				new_cursor: 7
			})
		);

		expect(await db.entries.count()).toBe(2);
		expect(await readCursor(db)).toBe(7);
	});

	it('deletes tombstoned ids', async () => {
		await applyPull(
			db,
			page({ entries: [makeEntry({ id: 'a' }), makeEntry({ id: 'b' })], new_cursor: 4 })
		);

		await applyPull(db, page({ tombstones: [{ id: 'a', rev: 5 }], new_cursor: 5 }));

		expect(await db.entries.get('a')).toBeUndefined();
		expect(await db.entries.get('b')).toBeDefined();
		expect(await readCursor(db)).toBe(5);
	});

	it('is atomic on failure', async () => {
		await applyPull(db, page({ entries: [makeEntry({ id: 'a' })], new_cursor: 3 }));

		// A row with no primary key: IndexedDB refuses it, so the whole page must roll back.
		const malformed = { ...makeEntry({ id: 'b' }), id: undefined } as unknown as Entry;
		await expect(applyPull(db, page({ entries: [malformed], new_cursor: 9 }))).rejects.toThrow();

		expect(await readCursor(db)).toBe(3);
		expect(await db.entries.count()).toBe(1);
	});

	it('is additive across a second pull from the new cursor', async () => {
		await applyPull(db, page({ entries: [makeEntry({ id: 'a' })], new_cursor: 3 }));
		await applyPull(db, page({ entries: [makeEntry({ id: 'b' })], new_cursor: 9 }));

		expect(await db.entries.get('a')).toBeDefined();
		expect(await db.entries.get('b')).toBeDefined();
		expect(await readCursor(db)).toBe(9);
	});

	it('applying an empty page still advances the cursor', async () => {
		await applyPull(db, page({ new_cursor: 5 }));

		expect(await readCursor(db)).toBe(5);
		expect(await db.entries.count()).toBe(0);
	});

	it('applies a page containing only tombstones', async () => {
		await applyPull(db, page({ entries: [makeEntry({ id: 'a' })], new_cursor: 1 }));
		await applyPull(db, page({ tombstones: [{ id: 'a', rev: 2 }], new_cursor: 2 }));

		expect(await db.entries.count()).toBe(0);
		expect(await readCursor(db)).toBe(2);
	});

	it('tolerates a tombstone naming an id never seen locally', async () => {
		await expect(
			applyPull(db, page({ tombstones: [{ id: 'never-pulled', rev: 1 }], new_cursor: 1 }))
		).resolves.toBeUndefined();

		expect(await readCursor(db)).toBe(1);
	});

	it('drops an entry that is tombstoned in the same page (the tombstone wins)', async () => {
		await applyPull(
			db,
			page({
				entries: [makeEntry({ id: 'a' })],
				tombstones: [{ id: 'a', rev: 2 }],
				new_cursor: 1
			})
		);

		expect(await db.entries.get('a')).toBeUndefined();
	});

	it('ignores a page whose cursor would move the mirror backward', async () => {
		await applyPull(db, page({ entries: [makeEntry({ id: 'a' })], new_cursor: 9 }));
		// As if a slower, stale pull response landed after a newer one already advanced the
		// mirror: applying it would let its tombstone erase a row the newer page confirmed
		// as live.
		await applyPull(db, page({ tombstones: [{ id: 'a', rev: 1 }], new_cursor: 3 }));

		expect(await db.entries.get('a')).toBeDefined();
		expect(await readCursor(db)).toBe(9);
	});

	it('still applies a page whose cursor exactly repeats the stored one', async () => {
		await applyPull(db, page({ entries: [makeEntry({ id: 'a' })], new_cursor: 5 }));
		await applyPull(db, page({ entries: [makeEntry({ id: 'b' })], new_cursor: 5 }));

		expect(await db.entries.get('b')).toBeDefined();
		expect(await readCursor(db)).toBe(5);
	});

	it('accepts a further pull after a prior one failed atomically', async () => {
		await applyPull(db, page({ entries: [makeEntry({ id: 'a' })], new_cursor: 3 }));
		const malformed = { ...makeEntry({ id: 'b' }), id: undefined } as unknown as Entry;
		await expect(applyPull(db, page({ entries: [malformed], new_cursor: 9 }))).rejects.toThrow();

		await applyPull(db, page({ entries: [makeEntry({ id: 'c' })], new_cursor: 4 }));

		expect(await readCursor(db)).toBe(4);
		expect(await db.entries.count()).toBe(2);
	});
});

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

describe('wipeMirror', () => {
	it('clears rows and the cursor but keeps the outbox', async () => {
		await applyPull(db, page({ entries: [makeEntry({ id: 'a' })], new_cursor: 5 }));
		await enqueue(db, { entity_id: 'a', action: 'update', payload: { body: 'unsent' } });

		await wipeMirror(db);

		expect(await db.entries.count()).toBe(0);
		expect(await readCursor(db)).toBe(0);
		expect(await pendingCount(db)).toBe(1);
	});

	it('is safe to call on an already-empty mirror', async () => {
		await expect(wipeMirror(db)).resolves.toBeUndefined();

		expect(await db.entries.count()).toBe(0);
		expect(await readCursor(db)).toBe(0);
	});
});
