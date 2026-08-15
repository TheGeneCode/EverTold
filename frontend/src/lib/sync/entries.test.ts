import { beforeEach, describe, expect, it, vi } from 'vitest';
import { syncPull, syncPush } from '$lib/sync/api';
import { db } from '$lib/sync/db';
import {
	createEntry,
	getEntry,
	listAllEntries,
	listEntries,
	patchEntry,
	publishEntry,
	setVisibility,
	trashEntry
} from '$lib/sync/entries';
import { getMirrorEntry, putEntry } from '$lib/sync/mirror';
import { makeEntry } from '$lib/sync/test-helpers';

// The facade's contract is "mirror + outbox, then *ask* the engine to sync". Stubbing the
// engine is what keeps these assertions about the queue rather than about a race with it.
vi.mock('$lib/sync/engine', () => ({ engine: { syncNow: vi.fn(() => Promise.resolve()) } }));
vi.mock('$lib/sync/api', () => ({ syncPull: vi.fn(), syncPush: vi.fn() }));
// Real implementation by default (a Dexie read) -- overridden in exactly one test to simulate
// one call being slower than another, without changing any other test's timing.
vi.mock('$lib/sync/mirror', async (importOriginal) => {
	const actual = await importOriginal<typeof import('$lib/sync/mirror')>();
	return { ...actual, getMirrorEntry: vi.fn(actual.getMirrorEntry) };
});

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

	it('createEntry carries answered_prompt_id into the mirror and the create op', async () => {
		const created = await createEntry('journal-1', {
			body: 'An answer.',
			answered_prompt_id: 'p1'
		});

		expect(await getEntry(created.id)).toMatchObject({ answered_prompt_id: 'p1' });
		const ops = await db.outbox.toArray();
		expect(ops[0].payload).toMatchObject({ answered_prompt_id: 'p1' });
	});

	it('createEntry defaults answered_prompt_id to null when absent', async () => {
		const created = await createEntry('journal-1', { body: 'Unprompted.' });

		expect(await getEntry(created.id)).toMatchObject({ answered_prompt_id: null });
	});

	it('createEntry treats an explicit null answered_prompt_id the same as omitting it', async () => {
		const created = await createEntry('journal-1', {
			body: 'Unprompted.',
			answered_prompt_id: null
		});

		expect(await getEntry(created.id)).toMatchObject({ answered_prompt_id: null });
		expect((await db.outbox.toArray())[0].payload).toMatchObject({ answered_prompt_id: null });
	});

	it('createEntry treats an explicit undefined answered_prompt_id the same as omitting it', async () => {
		const created = await createEntry('journal-1', {
			body: 'Unprompted.',
			answered_prompt_id: undefined
		});

		expect(await getEntry(created.id)).toMatchObject({ answered_prompt_id: null });
	});

	it('createEntry does NOT normalize an empty-string answered_prompt_id to null (documented gap, see QA findings)', async () => {
		// `draft.answered_prompt_id ?? null` only substitutes on null/undefined, so a caller that
		// passes '' -- reachable via write/+page.svelte's `searchParams.get('prompt')` on a
		// literal "?prompt=" -- sails through unmodified. This test pins the CURRENT behavior
		// (both mirror and outbox payload carry the empty string) so a future change is a
		// deliberate decision, not a silent regression either direction.
		const created = await createEntry('journal-1', { body: 'Odd link.', answered_prompt_id: '' });

		expect(await getEntry(created.id)).toMatchObject({ answered_prompt_id: '' });
		const ops = await db.outbox.toArray();
		expect(ops[0].payload).toMatchObject({ answered_prompt_id: '' });
	});

	it('a plain (non-prompt) create is unaffected by the answered_prompt_id field existing', async () => {
		const created = await createEntry('journal-1', { body: 'Just a memory, no prompt.' });

		expect(await getEntry(created.id)).toMatchObject({
			body: 'Just a memory, no prompt.',
			answered_prompt_id: null,
			status: 'draft'
		});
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

	it('listAllEntries spans every journal the mirror holds, unlike listEntries', async () => {
		await putEntry(db, makeEntry({ id: 'a', journal_id: 'journal-1' }));
		await putEntry(db, makeEntry({ id: 'b', journal_id: 'journal-2' }));

		const found = await listAllEntries();

		expect(found.map((entry) => entry.id).sort()).toEqual(['a', 'b']);
	});

	it('a write against an entry the mirror never saw is refused, not invented', async () => {
		await expect(patchEntry('missing', { body: 'x' })).rejects.toThrow(/not in the mirror/);
		expect(await db.outbox.count()).toBe(0);
	});
});

/**
 * QA finding (see SaveBar/VisibilityOverride review): nothing serializes a visibility change
 * against a publish tapped moments later. `VisibilityOverride.apply()` is fired
 * fire-and-forget (`void apply(...)`) from the toggle handler, and SaveBar's Save button has
 * no dependency on it -- so a writer who taps the privacy toggle and then Save, before the
 * toggle's own mirror read/write/enqueue chain has settled, is racing two independent op
 * chains into the outbox with no lock between them.
 *
 * `claim()` (outbox.ts) hands ops to the server in `seq` order, so whichever chain's
 * `enqueue()` call happens to run first wins the lower `seq` -- and that is a question of
 * which chain's *preceding* awaits (a mirror read, then a mirror write) happen to resolve
 * first, not a question of which button was tapped first. This test forces that adverse
 * interleaving deterministically (real IndexedDB latency varies; `fake-indexeddb` does not,
 * so the delay has to be injected) to pin the current, unguarded behavior.
 */
describe('visibility-change vs. publish ordering (undocumented race, see QA findings)', () => {
	beforeEach(async () => {
		vi.clearAllMocks();
		await db.entries.clear();
		await db.outbox.clear();
		await db.meta.clear();
	});

	it('a publish op can reach the outbox with a lower seq than a set_visibility op tapped first', async () => {
		await putEntry(db, makeEntry({ id: 'entry-1', status: 'draft', visibility: 'standing' }));

		// The toggle's read is the slow one here -- standing in for any real-device hiccup
		// (disk I/O, GC pause) that `fake-indexeddb`'s in-memory implementation never produces
		// on its own. Only the next call is affected; publishEntry's own read is untouched.
		vi.mocked(getMirrorEntry).mockImplementationOnce(async (mirrorDb, id) => {
			await new Promise((resolve) => setTimeout(resolve, 20));
			return mirrorDb.entries.get(id);
		});

		// The writer taps the visibility toggle...
		const visibilityWrite = setVisibility('entry-1', 'private', {});
		// ...then taps Save before the toggle's chain has resolved. Neither SaveBar nor
		// VisibilityOverride awaits or disables anything that would prevent this.
		const publishWrite = publishEntry('entry-1');
		await Promise.all([visibilityWrite, publishWrite]);

		const ops = await db.outbox.orderBy('seq').toArray();
		// BUG: publish lands first even though the toggle was tapped first. A server that
		// applies ops in seq order would publish the entry under its old (shared) visibility
		// before the privacy change ever lands -- exactly the exposure BACKLOG #2 set out to
		// close.
		expect(ops.map((op) => op.action)).toEqual(['publish', 'set_visibility']);
	});
});
