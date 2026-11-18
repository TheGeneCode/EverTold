import { describe, expect, it } from 'vitest';
import { merge, rank, tier, TIER_BODY, TIER_NAME, type Candidate } from '#lib/search/ranking.ts';

/** The same table as `backend/tests/test_search_ranking.py`; change one, change both. */
function candidate(entryId: string, overrides: Partial<Candidate> = {}): Candidate {
	return {
		entry_id: entryId,
		journal_id: 'j',
		title_hit: false,
		name_hit: false,
		body_hit: true,
		fts_score: null,
		created_at: '2026-01-01T00:00:00Z',
		...overrides
	};
}

describe('merge', () => {
	it('ORs hit flags for the same entry', () => {
		const merged = merge(
			[candidate('e1', { title_hit: true, body_hit: false })],
			[candidate('e1', { title_hit: false, body_hit: true })]
		);
		expect(merged).toHaveLength(1);
		expect(merged[0].title_hit).toBe(true);
		expect(merged[0].body_hit).toBe(true);
	});

	it('keeps the better bm25 score', () => {
		const merged = merge(
			[candidate('e1', { fts_score: -1 })],
			[candidate('e1', { fts_score: -5 })]
		);
		expect(merged).toHaveLength(1);
		expect(merged[0].fts_score).toBe(-5);
	});

	it('does not let a later null erase a real zero score', () => {
		const merged = merge(
			[candidate('e1', { fts_score: 0 })],
			[candidate('e1', { fts_score: null })]
		);
		expect(merged[0].fts_score).toBe(0);
	});

	it('accepts no passes at all', () => {
		expect(merge()).toEqual([]);
	});
});

describe('tier', () => {
	it.each([
		['title', { title_hit: true }, TIER_NAME],
		['name', { name_hit: true }, TIER_NAME],
		['body only', {}, TIER_BODY]
	])('puts a %s hit in the right band', (_label, overrides, expected) => {
		expect(tier(candidate('e1', overrides))).toBe(expected);
	});
});

describe('rank', () => {
	it('puts a title hit above a better-scoring body hit', () => {
		const titleHit = candidate('e1', { title_hit: true, fts_score: null });
		const bodyHit = candidate('e2', { body_hit: true, fts_score: -9 });
		expect(rank([bodyHit, titleHit])[0]).toEqual(titleHit);
	});

	it('shares the top tier between a name hit and a title hit', () => {
		const nameHit = candidate('e1', { name_hit: true, fts_score: -5 });
		const bodyHit = candidate('e2', { body_hit: true, fts_score: -5 });
		expect(rank([bodyHit, nameHit])[0]).toEqual(nameHit);
	});

	it('breaks a score tie by recency', () => {
		const older = candidate('e1', { fts_score: -5, created_at: '2026-01-01T00:00:00Z' });
		const newer = candidate('e2', { fts_score: -5, created_at: '2026-01-02T00:00:00Z' });
		expect(rank([older, newer])[0]).toEqual(newer);
	});

	it('does not treat a zero score as missing', () => {
		const scoredZero = candidate('e1', { fts_score: 0 });
		const neverScored = candidate('e2', { fts_score: null });
		expect(rank([neverScored, scoredZero])[0]).toEqual(scoredZero);
	});

	it('breaks an identical-timestamp tie by id, descending', () => {
		const lowId = candidate('aaa', { fts_score: -1 });
		const highId = candidate('zzz', { fts_score: -1 });
		expect(rank([lowId, highId]).map((item) => item.entry_id)).toEqual(['zzz', 'aaa']);
	});

	it('sorts ids of differing length descending, prefix included', () => {
		const shortId = candidate('id_a', { fts_score: -1 });
		const longId = candidate('id_aa', { fts_score: -1 });
		expect(rank([shortId, longId]).map((item) => item.entry_id)).toEqual(['id_aa', 'id_a']);
	});

	it('sorts an unparseable created_at last within its tier', () => {
		// Mirror rows are ISO strings straight from IndexedDB; `Date.parse` returns `NaN` for
		// anything that fails to parse, and `writtenAt` maps that to 0 so a row that cannot be
		// dated sorts behind one that can, rather than `NaN` propagating into the comparator and
		// making every comparison involving it return `false` (Array.sort would then leave it in
		// an unspecified position instead of last).
		const good = candidate('e1', { fts_score: -1, created_at: '2026-01-01T00:00:00Z' });
		const bad = candidate('e2', { fts_score: -1, created_at: 'not-a-date' });
		expect(rank([bad, good]).map((item) => item.entry_id)).toEqual(['e1', 'e2']);
	});

	it('treats an empty created_at the same as unparseable — sorts last', () => {
		const good = candidate('e1', { fts_score: -1, created_at: '2026-01-01T00:00:00Z' });
		const bad = candidate('e2', { fts_score: -1, created_at: '' });
		expect(rank([bad, good]).map((item) => item.entry_id)).toEqual(['e1', 'e2']);
	});

	it('falls back to the id tiebreak when every candidate has an unparseable created_at', () => {
		const a = candidate('aaa', { fts_score: -1, created_at: 'garbage' });
		const b = candidate('zzz', { fts_score: -1, created_at: 'also garbage' });
		expect(rank([a, b]).map((item) => item.entry_id)).toEqual(['zzz', 'aaa']);
	});

	it('is stable across shuffles of identical-but-for-id candidates', () => {
		const candidates = Array.from({ length: 6 }, (_, index) =>
			candidate(`id_${index}`, { fts_score: -5 })
		);
		const expected = rank(candidates).map((item) => item.entry_id);
		for (let shuffle = 0; shuffle < 10; shuffle += 1) {
			const shuffled = [...candidates].sort(() => Math.random() - 0.5);
			expect(rank(shuffled).map((item) => item.entry_id)).toEqual(expected);
		}
	});

	it('leaves the input array untouched', () => {
		const input = [candidate('aaa'), candidate('zzz')];
		rank(input);
		expect(input.map((item) => item.entry_id)).toEqual(['aaa', 'zzz']);
	});

	it('ranks an empty list', () => {
		expect(rank([])).toEqual([]);
	});
});
