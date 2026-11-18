import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import type { EvertoldDb } from '#lib/sync/db.ts';
import { wipeMirror } from '#lib/sync/mirror.ts';
import { freshDb } from '#lib/sync/test-helpers.ts';
import { markSeen, readSeenRev, SEEN_REV_KEY } from '#lib/viewer/readState.ts';

describe('the seen-rev watermark', () => {
	let db: EvertoldDb;

	beforeEach(() => {
		db = freshDb();
	});

	afterEach(async () => {
		await db.delete();
	});

	it('defaults to zero on a device that has never read anything', async () => {
		expect(await readSeenRev(db)).toBe(0);
	});

	it('remembers what was marked', async () => {
		await markSeen(db, 7);

		expect(await readSeenRev(db)).toBe(7);
	});

	it('never lowers the watermark', async () => {
		// Two tabs settling in either order, or a stale page finishing after a fresh one, must
		// not resurrect entries as "new".
		await markSeen(db, 10);
		await markSeen(db, 4);

		expect(await readSeenRev(db)).toBe(10);
	});

	it('ignores a repeat of the same rev', async () => {
		await markSeen(db, 10);
		await markSeen(db, 10);

		expect(await readSeenRev(db)).toBe(10);
	});

	it('survives wipeMirror', async () => {
		// A re-pull rebuilds the entries; re-announcing three months of family writing as "new"
		// would be worse than useless.
		await markSeen(db, 10);

		await wipeMirror(db);

		expect(await readSeenRev(db)).toBe(10);
	});

	it('treats a non-numeric stored value as never-read rather than throwing', async () => {
		// Nothing writes this shape today, but a corrupted or hand-edited row must degrade to
		// "show everything as new", not to a crashed feed.
		await db.meta.put({ key: SEEN_REV_KEY, value: 'nonsense' });

		expect(await readSeenRev(db)).toBe(0);
	});

	it('raises a watermark that was stored as nonsense', async () => {
		await db.meta.put({ key: SEEN_REV_KEY, value: null });

		await markSeen(db, 3);

		expect(await readSeenRev(db)).toBe(3);
	});
});
