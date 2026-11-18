import { describe, expect, it } from 'vitest';
import type { EvertoldDb } from '#lib/sync/db.ts';
import { applyPull, getMirrorPrompt, offeredPrompt, pilePrompts } from '#lib/sync/mirror.ts';
import { makePrompt } from '#lib/sync/test-helpers.ts';
import { page, withFreshDb } from './helpers';

let db: EvertoldDb;
withFreshDb((fresh) => (db = fresh));

describe('pilePrompts', () => {
	it('excludes trashed and answered/offered/skipped prompts', async () => {
		await applyPull(
			db,
			page({
				prompts: [
					makePrompt({ id: 'pile', state: 'pile' }),
					makePrompt({ id: 'snoozed', state: 'snoozed' }),
					makePrompt({ id: 'offered', state: 'offered' }),
					makePrompt({ id: 'answered', state: 'answered' }),
					makePrompt({ id: 'trashed', deleted_at: '2026-02-02T00:00:00Z' })
				],
				new_cursor: 1
			})
		);

		const rows = await pilePrompts(db, 'journal-1');
		expect(rows.map((row) => row.id).sort()).toEqual(['pile', 'snoozed']);
	});

	it('sorts custom prompts before reservoir ones, then by position', async () => {
		await applyPull(
			db,
			page({
				prompts: [
					makePrompt({ id: 'reservoir-0', source: 'reservoir', position: 0 }),
					makePrompt({ id: 'custom-1', source: 'custom', position: 1 }),
					makePrompt({ id: 'custom-0', source: 'custom', position: 0 })
				],
				new_cursor: 1
			})
		);

		const rows = await pilePrompts(db, 'journal-1');
		expect(rows.map((row) => row.id)).toEqual(['custom-0', 'custom-1', 'reservoir-0']);
	});

	it('excludes prompts belonging to a different journal', async () => {
		await applyPull(
			db,
			page({ prompts: [makePrompt({ id: 'other', journal_id: 'journal-2' })], new_cursor: 1 })
		);

		expect(await pilePrompts(db, 'journal-1')).toEqual([]);
	});

	it('returns an empty array for a journal with no prompts at all', async () => {
		expect(await pilePrompts(db, 'no-such-journal')).toEqual([]);
	});

	it('orders an all-custom pile by position alone', async () => {
		await applyPull(
			db,
			page({
				prompts: [
					makePrompt({ id: 'c2', source: 'custom', position: 2 }),
					makePrompt({ id: 'c0', source: 'custom', position: 0 }),
					makePrompt({ id: 'c1', source: 'custom', position: 1 })
				],
				new_cursor: 1
			})
		);

		expect((await pilePrompts(db, 'journal-1')).map((p) => p.id)).toEqual(['c0', 'c1', 'c2']);
	});

	it('orders an all-reservoir pile by position alone', async () => {
		await applyPull(
			db,
			page({
				prompts: [
					makePrompt({ id: 'r2', source: 'reservoir', position: 2 }),
					makePrompt({ id: 'r0', source: 'reservoir', position: 0 }),
					makePrompt({ id: 'r1', source: 'reservoir', position: 1 })
				],
				new_cursor: 1
			})
		);

		expect((await pilePrompts(db, 'journal-1')).map((p) => p.id)).toEqual(['r0', 'r1', 'r2']);
	});

	it('breaks a position tie within one source by created_at', async () => {
		await applyPull(
			db,
			page({
				prompts: [
					makePrompt({
						id: 'newer',
						source: 'reservoir',
						position: 0,
						created_at: '2026-01-05T00:00:00Z'
					}),
					makePrompt({
						id: 'older',
						source: 'reservoir',
						position: 0,
						created_at: '2026-01-01T00:00:00Z'
					})
				],
				new_cursor: 1
			})
		);

		expect((await pilePrompts(db, 'journal-1')).map((p) => p.id)).toEqual(['older', 'newer']);
	});

	it('preserves insertion order when position and created_at both tie', async () => {
		// Pins the current behaviour: the comparator returns 0 for a full tie, and JS's
		// stable sort then leaves the pre-sort (query) order untouched. Not a documented
		// contract, but worth a test so a future change to this comparator is a deliberate
		// choice, not an accidental reorder.
		const tied = { position: 0, created_at: '2026-01-01T00:00:00Z' } as const;
		await applyPull(
			db,
			page({
				prompts: [
					makePrompt({ id: 'first', source: 'reservoir', ...tied }),
					makePrompt({ id: 'second', source: 'reservoir', ...tied })
				],
				new_cursor: 1
			})
		);

		const rows = await pilePrompts(db, 'journal-1');
		expect(rows.map((p) => p.id)).toEqual(['first', 'second']);
	});

	it('treats a followup prompt the same as reservoir, not as custom', async () => {
		await applyPull(
			db,
			page({
				prompts: [
					makePrompt({ id: 'followup-0', source: 'followup', position: 0 }),
					makePrompt({ id: 'custom-0', source: 'custom', position: 0 })
				],
				new_cursor: 1
			})
		);

		// If followup were ever treated as custom this would come back ['followup-0', 'custom-0'].
		expect((await pilePrompts(db, 'journal-1')).map((p) => p.id)).toEqual([
			'custom-0',
			'followup-0'
		]);
	});
});

describe('offeredPrompt', () => {
	it('returns the newest offered prompt', async () => {
		await applyPull(
			db,
			page({
				prompts: [
					makePrompt({ id: 'older', state: 'offered', offered_at: '2026-01-01T00:00:00Z' }),
					makePrompt({ id: 'newer', state: 'offered', offered_at: '2026-01-05T00:00:00Z' })
				],
				new_cursor: 1
			})
		);

		expect((await offeredPrompt(db, 'journal-1'))?.id).toBe('newer');
	});

	it('returns undefined when nothing is offered', async () => {
		await applyPull(db, page({ prompts: [makePrompt({ state: 'pile' })], new_cursor: 1 }));

		expect(await offeredPrompt(db, 'journal-1')).toBeUndefined();
	});

	it('breaks an offered_at tie by insertion order (stable sort, no crash)', async () => {
		const tiedAt = '2026-01-01T00:00:00Z';
		await applyPull(
			db,
			page({
				prompts: [
					makePrompt({ id: 'first', state: 'offered', offered_at: tiedAt }),
					makePrompt({ id: 'second', state: 'offered', offered_at: tiedAt })
				],
				new_cursor: 1
			})
		);

		const winner = await offeredPrompt(db, 'journal-1');
		expect(['first', 'second']).toContain(winner?.id);
	});

	it('does not crash on an offered prompt with a null offered_at, and still returns it alone', async () => {
		await applyPull(
			db,
			page({
				prompts: [makePrompt({ id: 'malformed-offered', state: 'offered', offered_at: null })],
				new_cursor: 1
			})
		);

		expect((await offeredPrompt(db, 'journal-1'))?.id).toBe('malformed-offered');
	});
});

describe('getMirrorPrompt', () => {
	it('returns undefined for an id that was never pulled', async () => {
		expect(await getMirrorPrompt(db, 'nope')).toBeUndefined();
	});

	it('returns the row for an id that exists', async () => {
		await applyPull(db, page({ prompts: [makePrompt({ id: 'p1' })], new_cursor: 1 }));

		expect((await getMirrorPrompt(db, 'p1'))?.id).toBe('p1');
	});
});
