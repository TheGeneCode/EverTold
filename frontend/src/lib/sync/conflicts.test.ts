import { beforeEach, describe, expect, it, vi } from 'vitest';
import { findPair, keepBoth, keepOne, pendingConflicts } from '#lib/sync/conflicts.ts';
import { db } from '#lib/sync/db.ts';
import { listEntries } from '#lib/sync/entries.ts';
import { putEntry } from '#lib/sync/mirror.ts';
import { rememberAuth } from '#lib/sync/session.ts';
import { makeEntry } from '#lib/sync/test-helpers.ts';

// Same contract as entries.test.ts: these assertions are about the mirror and the outbox, not
// about racing a real sync cycle.
vi.mock('#lib/sync/engine.ts', () => ({ engine: { syncNow: vi.fn(() => Promise.resolve()) } }));
vi.mock('#lib/sync/api.ts', () => ({ syncPull: vi.fn(), syncPush: vi.fn() }));

/** The original and its conflict copy, both in the mirror. */
async function seedPair(
	overrides: {
		kept?: Parameters<typeof makeEntry>[0];
		other?: Parameters<typeof makeEntry>[0];
	} = {}
) {
	await putEntry(db, makeEntry({ id: 'kept-1', title: 'Clock', ...overrides.kept }));
	await putEntry(
		db,
		makeEntry({
			id: 'copy-1',
			title: 'Clock',
			body: 'B',
			conflict_of_entry_id: 'kept-1',
			...overrides.other
		})
	);
}

describe('conflict resolution', () => {
	beforeEach(async () => {
		vi.clearAllMocks();
		await db.entries.clear();
		await db.outbox.clear();
		await db.meta.clear();
		await rememberAuth(db, {
			status: { setup_complete: true, signed_in: true },
			person_id: 'person-1',
			journal_id: 'journal-1',
			is_steward: false,
			display_name: 'Marjorie',
			has_grants: false,
			default_surface: null
		});
	});

	it('pendingConflicts pairs a copy with its original', async () => {
		await seedPair();

		const pairs = await pendingConflicts();

		expect(pairs).toHaveLength(1);
		expect(pairs[0].kept.id).toBe('kept-1');
		expect(pairs[0].other.id).toBe('copy-1');
	});

	it('skips a copy whose original is missing', async () => {
		await putEntry(db, makeEntry({ id: 'copy-1', conflict_of_entry_id: 'gone' }));

		expect(await pendingConflicts()).toEqual([]);
	});

	it('still pairs a copy whose original is trashed - a trashed row is not a missing one', async () => {
		// This is what import produces when the archive re-offers an entry the writer has since
		// trashed (create_conflict_copy on the backend). A trashed original used to be treated
		// the same as a missing one and silently dropped here, which stranded the copy: no
		// screen ever offers a decision on a pair `pendingConflicts` refuses to return.
		await seedPair({ kept: { deleted_at: '2026-01-02T00:00:00Z' } });

		const pairs = await pendingConflicts();

		expect(pairs).toHaveLength(1);
		expect(pairs[0].kept.id).toBe('kept-1');
		expect(pairs[0].other.id).toBe('copy-1');
	});

	it('keepOne restores a trashed original back into My Journal', async () => {
		await seedPair({ kept: { deleted_at: '2026-01-02T00:00:00Z' } });
		const [pair] = await pendingConflicts();

		await keepOne(pair, pair.kept.id);

		expect((await db.entries.get('kept-1'))?.deleted_at).toBeNull();
		expect((await listEntries('journal-1')).map((entry) => entry.id)).toEqual(['kept-1']);
	});

	it('keepBoth leaves a trashed original in the trash and adds the copy as a live story', async () => {
		await seedPair({ kept: { deleted_at: '2026-01-02T00:00:00Z' } });
		const [pair] = await pendingConflicts();

		await keepBoth(pair);

		expect((await db.entries.get('kept-1'))?.deleted_at).not.toBeNull();
		expect((await listEntries('journal-1')).map((entry) => entry.id)).toEqual(['copy-1']);
	});

	it('keepOne(other) promotes the copy text onto a trashed original and restores it', async () => {
		// The likelier real shape than "keep the trashed original as-is": the writer picks the
		// re-imported version's text, and that choice must still pull the surviving row (kept)
		// out of the trash rather than promoting text onto a row that stays hidden.
		await seedPair({ kept: { deleted_at: '2026-01-02T00:00:00Z' } });
		const [pair] = await pendingConflicts();

		await keepOne(pair, pair.other.id);

		const kept = await db.entries.get('kept-1');
		expect(kept?.body).toBe('B');
		expect(kept?.deleted_at).toBeNull();
		expect((await db.entries.get('copy-1'))?.deleted_at).not.toBeNull();
		expect((await listEntries('journal-1')).map((entry) => entry.id)).toEqual(['kept-1']);
	});

	it('returns nothing when no journal is cached', async () => {
		await db.meta.clear();
		await seedPair();

		expect(await pendingConflicts()).toEqual([]);
	});

	it('keepBoth retitles the copy and clears the flag', async () => {
		await seedPair();
		const [pair] = await pendingConflicts();

		await keepBoth(pair);

		const copy = await db.entries.get('copy-1');
		expect(copy?.title).toBe('Clock (second version)');
		expect(copy?.is_conflict).toBe(0);
		// Both rows survive: "keep both" is the choice that discards nothing.
		expect(await db.entries.get('kept-1')).toBeDefined();
		expect(await pendingConflicts()).toEqual([]);
	});

	it('keepBoth queues an update op for the copy', async () => {
		await seedPair();
		const [pair] = await pendingConflicts();

		await keepBoth(pair);

		const ops = await db.outbox.toArray();
		expect(ops).toHaveLength(1);
		expect(ops[0]).toMatchObject({ action: 'update', entity_id: 'copy-1' });
	});

	it('keepBoth falls back to Untitled when neither version has a title', async () => {
		await seedPair({ kept: { title: null }, other: { title: '   ' } });
		const [pair] = await pendingConflicts();

		await keepBoth(pair);

		expect((await db.entries.get('copy-1'))?.title).toBe('Untitled (second version)');
	});

	it('keepOne(kept) trashes the copy only', async () => {
		await seedPair();
		const [pair] = await pendingConflicts();

		await keepOne(pair, pair.kept.id);

		expect((await db.entries.get('copy-1'))?.deleted_at).not.toBeNull();
		expect((await db.entries.get('kept-1'))?.deleted_at).toBeNull();
		expect((await db.entries.get('kept-1'))?.body).toBe('A memory.');
		const ops = await db.outbox.toArray();
		expect(ops).toHaveLength(1);
		expect(ops[0]).toMatchObject({ action: 'trash', entity_id: 'copy-1' });
	});

	it('keepOne(other) promotes the copy text onto the original', async () => {
		await seedPair();
		const [pair] = await pendingConflicts();

		await keepOne(pair, pair.other.id);

		expect((await db.entries.get('kept-1'))?.body).toBe('B');
		expect((await db.entries.get('copy-1'))?.deleted_at).not.toBeNull();
		const ops = await db.outbox.toArray();
		expect(ops).toContainEqual(expect.objectContaining({ action: 'update', entity_id: 'kept-1' }));
		expect(ops).toContainEqual(expect.objectContaining({ action: 'trash', entity_id: 'copy-1' }));
	});

	it('resolving clears the notice either way', async () => {
		await seedPair();
		const [pair] = await pendingConflicts();

		await keepOne(pair, pair.kept.id);

		expect(await pendingConflicts()).toEqual([]);
	});

	it('nothing is ever hard-deleted', async () => {
		await seedPair();
		await putEntry(db, makeEntry({ id: 'kept-2', title: 'Coast' }));
		await putEntry(db, makeEntry({ id: 'copy-2', title: 'Coast', conflict_of_entry_id: 'kept-2' }));
		const before = await db.entries.count();

		const pairs = await pendingConflicts();
		await keepBoth(pairs.filter((pair) => pair.other.id === 'copy-1')[0]);
		expect(await db.entries.count()).toBeGreaterThanOrEqual(before);

		await keepOne(pairs.filter((pair) => pair.other.id === 'copy-2')[0], 'kept-2');
		expect(await db.entries.count()).toBeGreaterThanOrEqual(before);
	});

	it('a resolved conflict stays resolved when the server re-asserts the flag', async () => {
		await seedPair();
		const [pair] = await pendingConflicts();
		await keepBoth(pair);

		// Exactly what the next pull does: the server's row still carries conflict_of_entry_id,
		// so putEntry rebuilds is_conflict = 1. The decision must outlive that.
		await putEntry(
			db,
			makeEntry({
				id: 'copy-1',
				title: 'Clock (second version)',
				conflict_of_entry_id: 'kept-1',
				rev: 9
			})
		);

		expect((await db.entries.get('copy-1'))?.is_conflict).toBe(1);
		expect(await pendingConflicts()).toEqual([]);
		// And it is a story in My Journal now, not a hidden copy.
		expect((await listEntries('journal-1')).map((entry) => entry.id)).toContain('copy-1');
	});

	it('an unresolved conflict copy stays out of My Journal', async () => {
		await seedPair();

		expect((await listEntries('journal-1')).map((entry) => entry.id)).toEqual(['kept-1']);
	});

	it('findPair returns undefined for an unknown id', async () => {
		await seedPair();
		const pairs = await pendingConflicts();

		expect(findPair(pairs, 'nope')).toBeUndefined();
	});

	describe('baseTitle precedence', () => {
		it('prefers the copy title over the kept title when both are present', async () => {
			await seedPair({ kept: { title: 'Clock' }, other: { title: 'Windmill' } });
			const [pair] = await pendingConflicts();

			await keepBoth(pair);

			expect((await db.entries.get('copy-1'))?.title).toBe('Windmill (second version)');
		});

		it('falls back to the kept title when the copy title is an empty string', async () => {
			await seedPair({ kept: { title: 'Clock' }, other: { title: '' } });
			const [pair] = await pendingConflicts();

			await keepBoth(pair);

			expect((await db.entries.get('copy-1'))?.title).toBe('Clock (second version)');
		});

		it('trims surrounding whitespace from the chosen title', async () => {
			await seedPair({ other: { title: '  Clock  ' } });
			const [pair] = await pendingConflicts();

			await keepBoth(pair);

			expect((await db.entries.get('copy-1'))?.title).toBe('Clock (second version)');
		});
	});

	describe('chained and degenerate conflict shapes', () => {
		it('a conflict chain resolves each pair independently', async () => {
			await putEntry(db, makeEntry({ id: 'root-1', title: 'Root' }));
			await putEntry(db, makeEntry({ id: 'mid-1', title: 'Mid', conflict_of_entry_id: 'root-1' }));
			await putEntry(db, makeEntry({ id: 'tip-1', title: 'Tip', conflict_of_entry_id: 'mid-1' }));

			const pairs = await pendingConflicts();
			expect(pairs).toHaveLength(2);
			const tipPair = findPair(pairs, 'tip-1');
			expect(tipPair?.kept.id).toBe('mid-1');

			await keepBoth(tipPair as NonNullable<typeof tipPair>);

			// Resolving the tip must not resolve or touch the mid-1 -> root-1 conflict.
			const remaining = await pendingConflicts();
			expect(remaining).toHaveLength(1);
			expect(remaining[0].other.id).toBe('mid-1');
			expect(await db.entries.count()).toBe(3);
		});

		it('a self-referential conflict copy is trashed, not hard-deleted', async () => {
			// Malformed server data: conflict_of_entry_id pointing at the row's own id.
			await putEntry(
				db,
				makeEntry({ id: 'loop-1', title: 'Loop', conflict_of_entry_id: 'loop-1' })
			);

			const pairs = await pendingConflicts();
			expect(pairs).toHaveLength(1);
			expect(pairs[0].kept.id).toBe(pairs[0].other.id);

			await keepOne(pairs[0], 'loop-1');

			const row = await db.entries.get('loop-1');
			expect(row).toBeDefined();
			expect(row?.deleted_at).not.toBeNull();
			expect(await db.entries.count()).toBe(1);
		});

		it('a trashed self-referential conflict never surfaces as a pair to begin with', async () => {
			// Not reachable through keepOne's restore branch: for a self-referential row, kept
			// and other are literally the same row, so "the original is trashed" and "the copy
			// is trashed" are the same fact. listConflicts already requires the copy (`other`) to
			// be live (is_deleted === 0), so a trashed self-conflict is filtered out upstream of
			// pendingConflicts entirely - there is no pair here for keepOne's restore-then-trash
			// sequence to run on, and none should be manufactured.
			await putEntry(
				db,
				makeEntry({
					id: 'loop-1',
					title: 'Loop',
					conflict_of_entry_id: 'loop-1',
					deleted_at: '2026-01-02T00:00:00Z'
				})
			);

			expect(await pendingConflicts()).toEqual([]);
		});
	});

	describe('bad caller input and TOCTOU races', () => {
		it('keepOne rejects an id that names neither version, touching nothing', async () => {
			await seedPair();
			const [pair] = await pendingConflicts();

			// An id belonging to neither version can only come from a caller bug, and in this one
			// place guessing wrong would rewrite or trash the wrong memory. keepOne throws rather
			// than falling into the "keep the copy" branch, and leaves both rows untouched.
			await expect(keepOne(pair, 'some-unrelated-id')).rejects.toThrow();

			expect((await db.entries.get('kept-1'))?.body).toBe('A memory.');
			expect((await db.entries.get('copy-1'))?.deleted_at).toBeNull();
			expect(await db.entries.count()).toBe(2);
		});

		it('keepOne(other) promotes text onto an original trashed in between (TOCTOU)', async () => {
			await seedPair();
			const [pair] = await pendingConflicts();
			// Simulate another device's sync trashing the original after this pair was listed but
			// before the writer's decision lands.
			await db.entries.update('kept-1', { deleted_at: '2026-01-03T00:00:00Z', is_deleted: 1 });

			await keepOne(pair, pair.other.id);

			const kept = await db.entries.get('kept-1');
			// FINDING: the copy's text is promoted onto the original, but the original stays
			// trashed - the writer's "keep this version" choice silently lands in the trash
			// instead of surfacing a conflict or restoring the entry. See report.
			expect(kept?.body).toBe('B');
			expect(kept?.deleted_at).not.toBeNull();
			expect((await db.entries.get('copy-1'))?.deleted_at).not.toBeNull();
			expect(await db.entries.count()).toBe(2);
		});

		it('keepBoth throws, not a silent no-op, if the copy was tombstoned first', async () => {
			await seedPair();
			const [pair] = await pendingConflicts();
			// Simulate a pull tombstoning the copy (bulkDelete) between listing and the writer's tap.
			await db.entries.delete('copy-1');

			await expect(keepBoth(pair)).rejects.toThrow();
			expect(await db.entries.count()).toBe(1);
		});

		it('keepOne(kept) throws without trashing the copy if the trashed original is tombstoned away before restore', async () => {
			// A second TOCTOU distinct from the stale-deleted_at one above: this one hits the new
			// restoreEntry call itself. Simulate a pull's bulkDelete removing the trashed original
			// from the mirror entirely between listing and the writer's tap - restoreEntry's own
			// getMirrorEntry lookup (not the stale `pair.kept` snapshot) sees it is gone and throws
			// before any write or enqueue happens, so the copy is left untouched rather than
			// getting trashed while the original it was meant to restore never came back.
			await seedPair({ kept: { deleted_at: '2026-01-02T00:00:00Z' } });
			const [pair] = await pendingConflicts();
			await db.entries.delete('kept-1');

			await expect(keepOne(pair, pair.kept.id)).rejects.toThrow();

			expect(await db.entries.get('kept-1')).toBeUndefined();
			expect((await db.entries.get('copy-1'))?.deleted_at).toBeNull();
			expect(await db.outbox.toArray()).toHaveLength(0);
		});
	});

	describe('idempotency (double invocation on a stale pair reference)', () => {
		it('keepBoth coalesces the outbox op instead of duplicating it', async () => {
			await seedPair();
			const [pair] = await pendingConflicts();

			await keepBoth(pair);
			await keepBoth(pair);

			const copy = await db.entries.get('copy-1');
			expect(copy?.title).toBe('Clock (second version)');
			expect(copy?.is_conflict).toBe(0);
			expect(await db.outbox.toArray()).toHaveLength(1);
			expect(await db.entries.count()).toBe(2);
		});

		it('keepOne(kept) is idempotent across a double call', async () => {
			await seedPair();
			const [pair] = await pendingConflicts();

			await keepOne(pair, pair.kept.id);
			await keepOne(pair, pair.kept.id);

			expect((await db.entries.get('copy-1'))?.deleted_at).not.toBeNull();
			expect((await db.entries.get('kept-1'))?.deleted_at).toBeNull();
			expect(await db.outbox.toArray()).toHaveLength(1);
			expect(await db.entries.count()).toBe(2);
		});

		it('keepOne(other) is idempotent across a double call', async () => {
			await seedPair();
			const [pair] = await pendingConflicts();

			await keepOne(pair, pair.other.id);
			await keepOne(pair, pair.other.id);

			expect((await db.entries.get('kept-1'))?.body).toBe('B');
			expect((await db.entries.get('copy-1'))?.deleted_at).not.toBeNull();
			// One coalesced 'update' op on kept-1, one coalesced 'trash' op on copy-1.
			expect(await db.outbox.toArray()).toHaveLength(2);
			expect(await db.entries.count()).toBe(2);
		});
	});
});
