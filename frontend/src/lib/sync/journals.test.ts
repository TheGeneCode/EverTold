import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { listJournals } from '#lib/api/journals.ts';
import { db } from '#lib/sync/db.ts';
import { cachedJournal, cachedJournals, refreshJournals } from '#lib/sync/journals.ts';
import { putJournals } from '#lib/sync/mirror.ts';
import { makeJournal } from '#lib/sync/test-helpers.ts';

/**
 * `journals.ts` is the cache-first / network-refresh shape the handoff calls out as
 * highest-risk: an offline boot must still name whose journal the tab points at, and
 * `refreshJournals` must never propagate a failure — every caller (`+layout.svelte`,
 * `feed/+page.svelte`) trusts that contract instead of wrapping every call in its own try/catch.
 *
 * Hard-wired to the app's singleton `db` (like `entries.test.ts`), so isolation is a wipe.
 */

vi.mock('#lib/api/journals.ts', () => ({ listJournals: vi.fn() }));

const mockedListJournals = vi.mocked(listJournals);

describe('cachedJournals / cachedJournal', () => {
	beforeEach(async () => {
		await db.journals.clear();
	});

	it('is empty before anything has ever been cached', async () => {
		expect(await cachedJournals()).toEqual([]);
	});

	it('reads back what was cached', async () => {
		await putJournals(db, [makeJournal({ id: 'j1' }), makeJournal({ id: 'j2' })]);

		expect((await cachedJournals()).map((journal) => journal.id)).toEqual(['j1', 'j2']);
	});

	it('cachedJournal is undefined for an id never cached', async () => {
		expect(await cachedJournal('nope')).toBeUndefined();
	});

	it('cachedJournal is undefined for an empty-string id', async () => {
		expect(await cachedJournal('')).toBeUndefined();
	});

	it('cachedJournal finds a specific journal by id', async () => {
		await putJournals(db, [makeJournal({ id: 'j1', journaler_display_name: 'Mary' })]);

		expect(await cachedJournal('j1')).toMatchObject({ journaler_display_name: 'Mary' });
	});
});

describe('refreshJournals', () => {
	beforeEach(async () => {
		vi.clearAllMocks();
		await db.journals.clear();
	});

	afterEach(() => {
		vi.clearAllMocks();
	});

	it('fetches, re-caches, and reports fresh on success', async () => {
		const fetched = [makeJournal({ id: 'from-server' })];
		mockedListJournals.mockResolvedValue(fetched);

		const result = await refreshJournals();

		expect(result).toEqual({ journals: fetched, fresh: true });
		expect((await cachedJournals()).map((journal) => journal.id)).toEqual(['from-server']);
	});

	it('drops a revoked journal from the cache on the next refresh', async () => {
		// Unlike entries and prompts (which sync through `pull` and are evicted by tombstones),
		// journals are the one cached entity that does not sync — nothing else would ever prune a
		// row the server has stopped sending. A Steward revoking a grant must make that journal
		// vanish from the switcher and the tab bar rather than linger, pointing at a journal
		// whose entries have already been evicted, until the next full sign-out.
		await putJournals(db, [makeJournal({ id: 'revoked' })]);
		mockedListJournals.mockResolvedValue([makeJournal({ id: 'still-here' })]);

		await refreshJournals();

		expect((await cachedJournals()).map((journal) => journal.id)).toEqual(['still-here']);
	});

	it('empties the cache when the last grant is revoked', async () => {
		await putJournals(db, [makeJournal({ id: 'revoked' })]);
		mockedListJournals.mockResolvedValue([]);

		await refreshJournals();

		expect(await cachedJournals()).toEqual([]);
	});

	it('falls back to the cache and reports not-fresh when the network call rejects', async () => {
		await putJournals(db, [makeJournal({ id: 'cached-only' })]);
		mockedListJournals.mockRejectedValue(new Error('offline'));

		const result = await refreshJournals();

		expect(result.fresh).toBe(false);
		expect(result.journals.map((journal) => journal.id)).toEqual(['cached-only']);
	});

	it('never throws even with an empty cache to fall back to', async () => {
		mockedListJournals.mockRejectedValue(new Error('offline'));

		await expect(refreshJournals()).resolves.toEqual({ journals: [], fresh: false });
	});

	it('falls back to the cache when the mirror write itself fails, not just the fetch', async () => {
		// `putJournals` runs inside the same try as `listJournals`, so a write-side failure
		// (e.g. a malformed row IndexedDB refuses) must be swallowed exactly like a network
		// failure — the docstring promises "any failure", not just a rejected fetch.
		await putJournals(db, [makeJournal({ id: 'cached-only' })]);
		const malformed = { ...makeJournal({ id: undefined as unknown as string }) };
		mockedListJournals.mockResolvedValue([malformed]);

		const result = await refreshJournals();

		expect(result.fresh).toBe(false);
		expect(result.journals.map((journal) => journal.id)).toEqual(['cached-only']);
	});
});
