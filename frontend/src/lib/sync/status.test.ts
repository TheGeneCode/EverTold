import { beforeEach, describe, expect, it } from 'vitest';
import { db } from '#lib/sync/db.ts';
import { enqueue } from '#lib/sync/outbox.ts';
import { chipFor } from '#lib/sync/status.ts';
import { queueRecording } from '#lib/sync/uploads.ts';

describe('chipFor', () => {
	beforeEach(async () => {
		// The facade and this module both point at the app's singleton connection, so
		// isolation is a wipe rather than a fresh database (see entries.test.ts).
		await db.entries.clear();
		await db.outbox.clear();
	});

	it('typing always wins, even with no queued op and no entry id', async () => {
		expect(await chipFor(null, true)).toBe('pending');
	});

	it('typing wins over a shared entry with nothing queued', async () => {
		expect(await chipFor('entry-1', true)).toBe('pending');
	});

	it('a null entry id with no typing is hidden', async () => {
		expect(await chipFor(null, false)).toBe('hidden');
	});

	it('an entry with a queued op is local, not shared', async () => {
		await enqueue(db, { entity_id: 'entry-1', action: 'update', payload: { body: 'x' } });

		expect(await chipFor('entry-1', false)).toBe('local');
	});

	it('an entry with no queued op is shared', async () => {
		expect(await chipFor('entry-1', false)).toBe('shared');
	});

	it('an entry with an unconfirmed recording is local, not shared', async () => {
		await db.pendingUploads.clear();
		await queueRecording(db, {
			entryId: 'entry-1',
			blob: new Blob([new Uint8Array([1])], { type: 'audio/webm' }),
			mime: 'audio/webm',
			durationMs: 1
		});

		expect(await chipFor('entry-1', false)).toBe('local');
		await db.pendingUploads.clear();
	});

	it('a queued op on a different entry does not leak into this one', async () => {
		await enqueue(db, { entity_id: 'entry-2', action: 'update', payload: { body: 'x' } });

		expect(await chipFor('entry-1', false)).toBe('shared');
	});

	it('an empty-string entry id is treated as a real id, not as "no entry"', async () => {
		// entryId === null is the only "no entry" sentinel the function checks; '' is falsy in
		// JS but not === null, so it must fall through to the pending lookup rather than hidden.
		expect(await chipFor('', false)).toBe('shared');
	});
});
