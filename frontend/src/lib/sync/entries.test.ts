import { beforeEach, describe, expect, it, vi } from 'vitest';
import { syncPull, syncPush } from '$lib/sync/api';
import { db } from '$lib/sync/db';
import {
	createEntry,
	getEntry,
	listEntries,
	patchEntry,
	publishEntry,
	trashEntry
} from '$lib/sync/entries';
import { putEntry } from '$lib/sync/mirror';
import { makeEntry } from '$lib/sync/test-helpers';

// The facade's contract is "mirror + outbox, then *ask* the engine to sync". Stubbing the
// engine is what keeps these assertions about the queue rather than about a race with it.
vi.mock('$lib/sync/engine', () => ({ engine: { syncNow: vi.fn(() => Promise.resolve()) } }));
vi.mock('$lib/sync/api', () => ({ syncPull: vi.fn(), syncPush: vi.fn() }));

describe('mirror-first entry facade', () => {
	beforeEach(async () => {
		vi.clearAllMocks();
		// The facade is hard-wired to the app's singleton connection, so isolation is a wipe
		// rather than a fresh database.
		await db.entries.clear();
		await db.outbox.clear();
		await db.meta.clear();
	});

	it('createEntry mirrors optimistically and queues a create', async () => {
		const created = await createEntry('journal-1', { body: 'A first memory.' });

		expect(await getEntry(created.id)).toMatchObject({ body: 'A first memory.', rev: 0 });
		const ops = await db.outbox.toArray();
		expect(ops).toHaveLength(1);
		expect(ops[0]).toMatchObject({ action: 'create', entity_id: created.id, base_rev: null });
		expect(ops[0].payload).toMatchObject({ journal_id: 'journal-1' });
	});

	it('patchEntry sends the mirrored rev as base_rev', async () => {
		await putEntry(db, makeEntry({ rev: 4 }));

		await patchEntry('entry-1', { body: 'Edited.' });

		expect((await db.outbox.toArray())[0].base_rev).toBe(4);
	});

	it('patchEntry on an unsynced row sends a null base_rev', async () => {
		await putEntry(db, makeEntry({ rev: 0 }));

		await patchEntry('entry-1', { body: 'Edited.' });

		expect((await db.outbox.toArray())[0].base_rev).toBeNull();
	});

	it('repeated patches coalesce to one op and keep the original base_rev', async () => {
		await putEntry(db, makeEntry({ rev: 4 }));

		await patchEntry('entry-1', { body: 'One.' });
		await patchEntry('entry-1', { body: 'Two.' });
		await patchEntry('entry-1', { body: 'Three.' });

		const ops = await db.outbox.toArray();
		expect(ops).toHaveLength(1);
		expect(ops[0].base_rev).toBe(4);
		expect(ops[0].payload).toMatchObject({ body: 'Three.' });
		expect((await getEntry('entry-1'))?.body).toBe('Three.');
	});

	it('publishEntry moves the mirrored status without waiting for the server', async () => {
		await putEntry(db, makeEntry({ status: 'draft' }));

		await publishEntry('entry-1');

		expect((await getEntry('entry-1'))?.status).toBe('published');
		expect((await db.outbox.toArray())[0].action).toBe('publish');
	});

	it('trashEntry hides the row from listEntries', async () => {
		await putEntry(db, makeEntry());

		await trashEntry('entry-1');

		expect(await listEntries('journal-1')).toHaveLength(0);
		expect(await listEntries('journal-1', { trashed: true })).toHaveLength(1);
	});

	it('listEntries reads the mirror with no network', async () => {
		await putEntry(db, makeEntry({ id: 'a', created_at: '2026-01-03T00:00:00Z' }));
		await putEntry(db, makeEntry({ id: 'b', created_at: '2026-01-02T00:00:00Z' }));
		await putEntry(db, makeEntry({ id: 'c', created_at: '2026-01-01T00:00:00Z' }));

		const found = await listEntries('journal-1');

		expect(found.map((entry) => entry.id)).toEqual(['a', 'b', 'c']);
		expect(syncPull).not.toHaveBeenCalled();
		expect(syncPush).not.toHaveBeenCalled();
	});

	it('a write against an entry the mirror never saw is refused, not invented', async () => {
		await expect(patchEntry('missing', { body: 'x' })).rejects.toThrow(/not in the mirror/);
		expect(await db.outbox.count()).toBe(0);
	});
});
