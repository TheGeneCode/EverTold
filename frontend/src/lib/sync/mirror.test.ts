import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import type { Entry } from '$lib/api/entries';
import type { EvertoldDb } from '$lib/sync/db';
import {
	applyPull,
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
});
