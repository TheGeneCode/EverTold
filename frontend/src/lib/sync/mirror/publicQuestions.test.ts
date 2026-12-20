import { describe, expect, it } from 'vitest';
import type { EvertoldDb } from '#lib/sync/db.ts';
import { applyPull, publicQuestionsAbout, publicQuestionsFor } from '#lib/sync/mirror.ts';
import { makePrompt } from '#lib/sync/test-helpers.ts';
import { page, withFreshDb } from './helpers';

let db: EvertoldDb;
withFreshDb((fresh) => (db = fresh));

describe('publicQuestionsAbout', () => {
	it('returns only public rows for that entry', async () => {
		await applyPull(
			db,
			page({
				prompts: [
					makePrompt({
						id: 'public-x',
						about_entry_id: 'entry-x',
						visibility: 'public',
						author_person_id: 'ruth'
					}),
					makePrompt({
						id: 'private-x',
						about_entry_id: 'entry-x',
						visibility: 'private',
						author_person_id: 'ruth'
					}),
					makePrompt({
						id: 'public-y',
						about_entry_id: 'entry-y',
						visibility: 'public',
						author_person_id: 'ruth'
					})
				],
				new_cursor: 1
			})
		);

		const rows = await publicQuestionsAbout(db, 'entry-x', null);
		expect(rows.map((row) => row.id)).toEqual(['public-x']);
	});

	it("excludes the reader's own", async () => {
		await applyPull(
			db,
			page({
				prompts: [
					makePrompt({
						id: 'mine',
						about_entry_id: 'entry-x',
						visibility: 'public',
						author_person_id: 'ruth'
					}),
					makePrompt({
						id: 'theirs',
						about_entry_id: 'entry-x',
						visibility: 'public',
						author_person_id: 'mary'
					})
				],
				new_cursor: 1
			})
		);

		const rows = await publicQuestionsAbout(db, 'entry-x', 'ruth');
		expect(rows.map((row) => row.id)).toEqual(['theirs']);
	});

	it('excludes tombstoned and template rows', async () => {
		await applyPull(
			db,
			page({
				prompts: [
					makePrompt({
						id: 'trashed',
						about_entry_id: 'entry-x',
						visibility: 'public',
						author_person_id: 'mary',
						deleted_at: '2026-02-02T00:00:00Z'
					}),
					makePrompt({
						id: 'template',
						about_entry_id: 'entry-x',
						visibility: 'public',
						author_person_id: 'mary',
						state: 'template'
					})
				],
				new_cursor: 1
			})
		);

		expect(await publicQuestionsAbout(db, 'entry-x', null)).toEqual([]);
	});

	it('excludes an authorless row', async () => {
		await applyPull(
			db,
			page({
				prompts: [
					makePrompt({
						id: 'authorless',
						about_entry_id: 'entry-x',
						visibility: 'public',
						author_person_id: null
					})
				],
				new_cursor: 1
			})
		);

		expect(await publicQuestionsAbout(db, 'entry-x', null)).toEqual([]);
	});

	it('is newest first', async () => {
		await applyPull(
			db,
			page({
				prompts: [
					makePrompt({
						id: 'oldest',
						about_entry_id: 'entry-x',
						visibility: 'public',
						author_person_id: 'mary',
						created_at: '2026-01-01T00:00:00Z'
					}),
					makePrompt({
						id: 'newest',
						about_entry_id: 'entry-x',
						visibility: 'public',
						author_person_id: 'mary',
						created_at: '2026-03-01T00:00:00Z'
					}),
					makePrompt({
						id: 'middle',
						about_entry_id: 'entry-x',
						visibility: 'public',
						author_person_id: 'mary',
						created_at: '2026-02-01T00:00:00Z'
					})
				],
				new_cursor: 1
			})
		);

		const rows = await publicQuestionsAbout(db, 'entry-x', null);
		expect(rows.map((row) => row.id)).toEqual(['newest', 'middle', 'oldest']);
	});

	it("excludes a row that is both the reader's own and tombstoned", async () => {
		// The four filter clauses are independent ANDs, so this is not a real ordering hazard in
		// the implementation — but it is the one combination the existing suite never actually
		// exercises together, and the handoff named it directly (risk area #1).
		await applyPull(
			db,
			page({
				prompts: [
					makePrompt({
						id: 'mine-trashed',
						about_entry_id: 'entry-x',
						visibility: 'public',
						author_person_id: 'ruth',
						deleted_at: '2026-02-02T00:00:00Z'
					})
				],
				new_cursor: 1
			})
		);

		expect(await publicQuestionsAbout(db, 'entry-x', 'ruth')).toEqual([]);
	});

	it('leaves a private question about the same entry out entirely', async () => {
		// The compound `[about_entry_id+visibility]` index is queried with a literal 'public' —
		// a private question about the identical entry must never surface here even indirectly.
		await applyPull(
			db,
			page({
				prompts: [
					makePrompt({
						id: 'private-x',
						about_entry_id: 'entry-x',
						visibility: 'private',
						author_person_id: 'mary'
					})
				],
				new_cursor: 1
			})
		);

		expect(await publicQuestionsAbout(db, 'entry-x', null)).toEqual([]);
	});
});

describe('publicQuestionsFor', () => {
	it('scopes to one journal', async () => {
		await applyPull(
			db,
			page({
				prompts: [
					makePrompt({
						id: 'here',
						journal_id: 'journal-1',
						visibility: 'public',
						author_person_id: 'mary'
					}),
					makePrompt({
						id: 'elsewhere',
						journal_id: 'journal-2',
						visibility: 'public',
						author_person_id: 'mary'
					})
				],
				new_cursor: 1
			})
		);

		const rows = await publicQuestionsFor(db, 'journal-1', null);
		expect(rows.map((row) => row.id)).toEqual(['here']);
	});

	// Both functions delegate to the private `publicQuestionsBy`, so the filter cells on
	// `publicQuestionsAbout` cover both; the tests below prove the For path runs that shared
	// filter and not just its own index.

	it('keeps a live row while dropping a template and a deleted one', async () => {
		await applyPull(
			db,
			page({
				prompts: [
					makePrompt({
						id: 'live',
						journal_id: 'journal-1',
						visibility: 'public',
						author_person_id: 'mary'
					}),
					makePrompt({
						id: 'template',
						journal_id: 'journal-1',
						visibility: 'public',
						author_person_id: 'mary',
						state: 'template'
					}),
					makePrompt({
						id: 'trashed',
						journal_id: 'journal-1',
						visibility: 'public',
						author_person_id: 'mary',
						deleted_at: '2026-02-02T00:00:00Z'
					})
				],
				new_cursor: 1
			})
		);

		const rows = await publicQuestionsFor(db, 'journal-1', null);
		expect(rows.map((row) => row.id)).toEqual(['live']);
	});

	it("excludes the reader's own", async () => {
		await applyPull(
			db,
			page({
				prompts: [
					makePrompt({
						id: 'mine',
						journal_id: 'journal-1',
						visibility: 'public',
						author_person_id: 'ruth'
					}),
					makePrompt({
						id: 'theirs',
						journal_id: 'journal-1',
						visibility: 'public',
						author_person_id: 'mary'
					})
				],
				new_cursor: 1
			})
		);

		const rows = await publicQuestionsFor(db, 'journal-1', 'ruth');
		expect(rows.map((row) => row.id)).toEqual(['theirs']);
	});

	it('excludes tombstoned, template and authorless rows, and a private sibling', async () => {
		await applyPull(
			db,
			page({
				prompts: [
					makePrompt({
						id: 'trashed',
						journal_id: 'journal-1',
						visibility: 'public',
						author_person_id: 'mary',
						deleted_at: '2026-02-02T00:00:00Z'
					}),
					makePrompt({
						id: 'template',
						journal_id: 'journal-1',
						visibility: 'public',
						author_person_id: 'mary',
						state: 'template'
					}),
					makePrompt({
						id: 'authorless',
						journal_id: 'journal-1',
						visibility: 'public',
						author_person_id: null
					}),
					makePrompt({
						id: 'private',
						journal_id: 'journal-1',
						visibility: 'private',
						author_person_id: 'mary'
					})
				],
				new_cursor: 1
			})
		);

		expect(await publicQuestionsFor(db, 'journal-1', null)).toEqual([]);
	});

	it("excludes a row that is both the reader's own and tombstoned", async () => {
		await applyPull(
			db,
			page({
				prompts: [
					makePrompt({
						id: 'mine-trashed',
						journal_id: 'journal-1',
						visibility: 'public',
						author_person_id: 'ruth',
						deleted_at: '2026-02-02T00:00:00Z'
					})
				],
				new_cursor: 1
			})
		);

		expect(await publicQuestionsFor(db, 'journal-1', 'ruth')).toEqual([]);
	});

	it('is newest first', async () => {
		await applyPull(
			db,
			page({
				prompts: [
					makePrompt({
						id: 'oldest',
						journal_id: 'journal-1',
						visibility: 'public',
						author_person_id: 'mary',
						created_at: '2026-01-01T00:00:00Z'
					}),
					makePrompt({
						id: 'newest',
						journal_id: 'journal-1',
						visibility: 'public',
						author_person_id: 'mary',
						created_at: '2026-03-01T00:00:00Z'
					}),
					makePrompt({
						id: 'middle',
						journal_id: 'journal-1',
						visibility: 'public',
						author_person_id: 'mary',
						created_at: '2026-02-01T00:00:00Z'
					})
				],
				new_cursor: 1
			})
		);

		const rows = await publicQuestionsFor(db, 'journal-1', null);
		expect(rows.map((row) => row.id)).toEqual(['newest', 'middle', 'oldest']);
	});
});
