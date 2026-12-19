import { beforeEach, describe, expect, it, vi } from 'vitest';
import { syncPull, syncPush } from '#lib/sync/api.ts';
import { db } from '#lib/sync/db.ts';
import {
	createEntry,
	getEntry,
	listAllEntries,
	listEntries,
	patchEntry,
	publishEntry,
	setVisibility,
	trashEntry
} from '#lib/sync/entries.ts';
import { getMirrorEntry, putEntry } from '#lib/sync/mirror.ts';
import { makeEntry } from '#lib/sync/test-helpers.ts';

// The facade's contract is "mirror + outbox, then *ask* the engine to sync". Stubbing the
// engine is what keeps these assertions about the queue rather than about a race with it.
vi.mock('#lib/sync/engine.ts', () => ({ engine: { syncNow: vi.fn(() => Promise.resolve()) } }));
vi.mock('#lib/sync/api.ts', () => ({ syncPull: vi.fn(), syncPush: vi.fn() }));
// Real implementation by default (a Dexie read) -- overridden in exactly one test to simulate
// one call being slower than another, without changing any other test's timing.
vi.mock('#lib/sync/mirror.ts', async (importOriginal) => {
	const actual = await importOriginal<typeof import('#lib/sync/mirror.ts')>();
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

	it('createEntry writes predicted targets to the mirror but not the outbox', async () => {
		const created = await createEntry(
			'journal-1',
			{ visibility: 'custom' },
			{ person_ids: ['asker'] }
		);

		expect(await getEntry(created.id)).toMatchObject({ person_ids: ['asker'] });
		const ops = await db.outbox.toArray();
		expect(ops[0].payload).not.toHaveProperty('person_ids');
		expect(ops[0].payload).not.toHaveProperty('audience_ids');
	});

	it('createEntry without a prediction mirrors empty lists', async () => {
		const created = await createEntry('journal-1', {});

		expect(await getEntry(created.id)).toMatchObject({ audience_ids: [], person_ids: [] });
	});

	it('setVisibility custom writes targets to the mirror', async () => {
		await putEntry(db, makeEntry({ id: 'entry-1', visibility: 'standing' }));

		await setVisibility('entry-1', 'custom', { audience_ids: ['a1'], person_ids: ['p1'] });

		expect(await getEntry('entry-1')).toMatchObject({
			visibility: 'custom',
			audience_ids: ['a1'],
			person_ids: ['p1']
		});
		const ops = await db.outbox.toArray();
		expect(ops[0].payload).toEqual({
			visibility: 'custom',
			audience_ids: ['a1'],
			person_ids: ['p1']
		});
	});

	it('setVisibility to private clears mirrored targets', async () => {
		await putEntry(
			db,
			makeEntry({ id: 'entry-1', visibility: 'custom', audience_ids: ['a1'], person_ids: ['p1'] })
		);

		await setVisibility('entry-1', 'private');

		expect(await getEntry('entry-1')).toMatchObject({ audience_ids: [], person_ids: [] });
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
 * Regression coverage for the local half of the publish/visibility ordering race: nothing used to serialize a
 * visibility change against a publish tapped moments later. `VisibilityOverride.apply()` is
 * fired fire-and-forget (`void apply(...)`) from the toggle handler, and SaveBar's Save button
 * had no dependency on it -- so a writer who tapped the privacy toggle and then Save, before
 * the toggle's own mirror read/write/enqueue chain had settled, was racing two independent op
 * chains into the outbox with no lock between them.
 *
 * `patchEntry`, `simpleOp` (publish/trash/restore) and `setVisibility` now all funnel through
 * `serialized()`, a per-entity call chain: a second call for the same entry id queues behind
 * the first's full read-write-enqueue cycle instead of racing its read. This test forces the
 * adverse interleaving that used to flip the outcome (real IndexedDB latency varies;
 * `fake-indexeddb` does not, so the delay has to be injected) and asserts the ops now land in
 * call order regardless.
 *
 * This covers the *local* half. The pull-vs-local half — a `syncPull` response landing
 * mid-sequence via `mirror.ts`'s `applyPull`, which writes to the same row outside this lock —
 * is closed by `applyPull` parking unacked pulls (`mirror/deferred.test.ts`).
 */
describe('visibility-change vs. publish ordering', () => {
	beforeEach(async () => {
		vi.clearAllMocks();
		await db.entries.clear();
		await db.outbox.clear();
		await db.meta.clear();
	});

	it('a set_visibility call always reaches the outbox before a publish tapped moments later', async () => {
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
		// ...then taps Save before the toggle's chain has resolved. `serialized()` is what now
		// makes this safe: publishEntry's own read-write cycle queues behind the toggle's,
		// artificial delay or not.
		const publishWrite = publishEntry('entry-1');
		await Promise.all([visibilityWrite, publishWrite]);

		const ops = await db.outbox.orderBy('seq').toArray();
		expect(ops.map((op) => op.action)).toEqual(['set_visibility', 'publish']);
		// And the mirror itself carries both changes, not whichever call's write happened to
		// land last.
		expect(await getEntry('entry-1')).toMatchObject({ visibility: 'private', status: 'published' });
	});

	it('three interleaved calls for the same entry apply in invocation order and all persist', async () => {
		await putEntry(
			db,
			makeEntry({ id: 'entry-1', status: 'draft', visibility: 'standing', body: 'Original.' })
		);

		// Only the first call's read is slow -- same technique as the two-call test above, forcing
		// the adverse interleaving where the last-invoked call's read could otherwise land first.
		vi.mocked(getMirrorEntry).mockImplementationOnce(async (mirrorDb, id) => {
			await new Promise((resolve) => setTimeout(resolve, 20));
			return mirrorDb.entries.get(id);
		});

		const patch = patchEntry('entry-1', { body: 'Edited.' });
		const visibility = setVisibility('entry-1', 'private', {});
		const publish = publishEntry('entry-1');
		await Promise.all([patch, visibility, publish]);

		const ops = await db.outbox.orderBy('seq').toArray();
		expect(ops.map((op) => op.action)).toEqual(['update', 'set_visibility', 'publish']);
		// Every field each call touched survives -- not just whichever call wrote last.
		expect(await getEntry('entry-1')).toMatchObject({
			body: 'Edited.',
			visibility: 'private',
			status: 'published'
		});
	});

	it('calls for different entry ids are not serialized against each other', async () => {
		await putEntry(db, makeEntry({ id: 'entry-1', body: 'Original 1.' }));
		await putEntry(db, makeEntry({ id: 'entry-2', body: 'Original 2.' }));

		// entry-1's read is slow; entry-2's is untouched. If the lock were keyed globally rather
		// than per entity id, entry-2's write would queue behind entry-1's delay too.
		vi.mocked(getMirrorEntry).mockImplementationOnce(async (mirrorDb, id) => {
			await new Promise((resolve) => setTimeout(resolve, 20));
			return mirrorDb.entries.get(id);
		});

		const order: string[] = [];
		const slow = patchEntry('entry-1', { body: 'Slow.' }).then(() => order.push('entry-1'));
		const fast = patchEntry('entry-2', { body: 'Fast.' }).then(() => order.push('entry-2'));
		await Promise.all([slow, fast]);

		expect(order).toEqual(['entry-2', 'entry-1']);
		expect((await getEntry('entry-1'))?.body).toBe('Slow.');
		expect((await getEntry('entry-2'))?.body).toBe('Fast.');
	});

	it('concurrent patchEntry calls for the same entry still coalesce to one outbox op', async () => {
		await putEntry(db, makeEntry({ id: 'entry-1', rev: 4 }));

		// Fired concurrently, not awaited one at a time -- exercises enqueue()'s coalescing
		// through the serialized() queue rather than relying on the caller to await between
		// calls the way the plain "repeated patches coalesce" test above does.
		await Promise.all([
			patchEntry('entry-1', { body: 'One.' }),
			patchEntry('entry-1', { body: 'Two.' }),
			patchEntry('entry-1', { body: 'Three.' })
		]);

		const ops = await db.outbox.toArray();
		expect(ops).toHaveLength(1);
		expect(ops[0].payload).toMatchObject({ body: 'Three.' });
		expect(ops[0].base_rev).toBe(4);
		expect((await getEntry('entry-1'))?.body).toBe('Three.');
	});

	it('a call that fails does not strand a later call for the same entry id', async () => {
		await putEntry(db, makeEntry({ id: 'entry-1', body: 'Original.' }));

		// Simulates a transient read failure on the FIRST queued call only (e.g. an IndexedDB
		// hiccup) -- distinct from the "entry not in mirror" rejection, which never enqueues a
		// prior write for the lock to have chained off of in the first place.
		vi.mocked(getMirrorEntry).mockImplementationOnce(async () => {
			throw new Error('simulated transient read failure');
		});

		const failing = patchEntry('entry-1', { body: 'Should not land.' });
		const following = patchEntry('entry-1', { body: 'Should land.' });

		await expect(failing).rejects.toThrow('simulated transient read failure');
		await expect(following).resolves.toMatchObject({ body: 'Should land.' });
		expect((await getEntry('entry-1'))?.body).toBe('Should land.');
		// The failed call's own op must never have reached the outbox.
		const ops = await db.outbox.toArray();
		expect(ops).toHaveLength(1);
		expect(ops[0].payload).toMatchObject({ body: 'Should land.' });
	});
});
