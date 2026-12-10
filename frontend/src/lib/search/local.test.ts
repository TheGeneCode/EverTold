import { describe, expect, it } from 'vitest';
import type { MirrorEntry, MirrorJournal } from '#lib/sync/db.ts';
import { MAX_HITS, searchMirror } from '#lib/search/local.ts';
import { EMPTY_RESULT } from '#lib/search/types.ts';

/**
 * Local fixtures rather than `#lib/sync/test-helpers`, for the reason `viewer/feed.test.ts`
 * gives: this spec runs in the `server` Vitest project and `searchMirror` is pure — it is
 * handed rows, it does not go looking for them.
 */
function entry(overrides: Partial<MirrorEntry> = {}): MirrorEntry {
	return {
		id: 'entry-1',
		journal_id: 'mary-journal',
		title: null,
		body: 'A memory.',
		status: 'published',
		visibility: 'standing',
		occurred_precision: 'unknown',
		occurred_start: null,
		occurred_end: null,
		era_label: null,
		answered_prompt_id: null,
		answered_prompt_text: null,
		conflict_of_entry_id: null,
		attachments: [],
		created_at: '2026-07-21T10:00:00Z',
		updated_at: '2026-07-21T10:00:00Z',
		deleted_at: null,
		rev: 1,
		is_deleted: 0,
		is_conflict: 0,
		...overrides
	};
}

function journal(overrides: Partial<MirrorJournal> = {}): MirrorJournal {
	return {
		id: 'mary-journal',
		journaler_person_id: 'mary',
		journaler_display_name: 'Mary',
		title: "Mary's journal",
		default_audience_id: null,
		cadence: 'off',
		cadence_n: null,
		timezone: 'Europe/London',
		created_at: '2026-01-01T00:00:00Z',
		...overrides
	};
}

const MARY = journal();

function recording(transcript: string | null): MirrorEntry['attachments'][number] {
	return {
		id: 'rec-1',
		entry_id: 'entry-1',
		kind: 'audio',
		mime: 'audio/webm',
		sha256: 'a'.repeat(64),
		size_bytes: 10,
		original_filename: null,
		caption: null,
		position: 0,
		width: null,
		height: null,
		duration_ms: 1000,
		transcript,
		transcript_status: transcript === null ? 'none' : 'done',
		transcript_source: transcript === null ? null : 'machine',
		created_at: '2026-07-21T10:00:00Z',
		updated_at: '2026-07-21T10:00:00Z'
	};
}

describe('searchMirror transcripts', () => {
	it('matches a spoken word and snippets from the transcript', () => {
		const result = searchMirror(
			[entry({ body: 'A memory.', attachments: [recording('Grandpa played the accordion.')] })],
			[MARY],
			'accordion'
		);
		const hit = result.groups[0].hits[0];
		expect(hit.entry_id).toBe('entry-1');
		expect(hit.snippet.text).toContain('accordion');
		expect(hit.snippet.marks.length).toBeGreaterThan(0);
	});

	it('prefers the body snippet when both match', () => {
		const result = searchMirror(
			[
				entry({
					body: 'The accordion was red.',
					attachments: [recording('He played the accordion.')]
				})
			],
			[MARY],
			'accordion'
		);
		expect(result.groups[0].hits[0].snippet.text).toContain('was red');
	});

	it('tolerates attachments without a transcript field', () => {
		const legacy = entry({ attachments: undefined as unknown as MirrorEntry['attachments'] });
		expect(() => searchMirror([legacy], [MARY], 'accordion')).not.toThrow();
		const noText = entry({ attachments: [recording(null)] });
		expect(searchMirror([noText], [MARY], 'accordion').groups).toEqual([]);
	});
});

describe('searchMirror photo captions', () => {
	it('matches a caption offline and snippets from it', () => {
		const photo = { ...recording(null), kind: 'photo' as const, caption: "Ruth's wedding" };
		const result = searchMirror(
			[entry({ body: 'A day out.', attachments: [photo] })],
			[MARY],
			'wedding'
		);
		const hit = result.groups[0].hits[0];
		expect(hit.entry_id).toBe('entry-1');
		expect(hit.snippet.text).toContain('wedding');
		expect(hit.snippet.marks.length).toBeGreaterThan(0);
	});

	it('does not throw on legacy rows without attachments', () => {
		const legacy = entry({ attachments: undefined as unknown as MirrorEntry['attachments'] });
		expect(() => searchMirror([legacy], [MARY], 'wedding')).not.toThrow();
	});
});

describe('searchMirror', () => {
	it('excludes trashed entries', () => {
		const result = searchMirror(
			[entry({ body: 'Ruth came to tea.', is_deleted: 1, deleted_at: '2026-07-22T10:00:00Z' })],
			[MARY],
			'ruth'
		);
		expect(result.groups).toEqual([]);
	});

	it('includes drafts', () => {
		const result = searchMirror(
			[entry({ body: 'Ruth came to tea.', status: 'draft' })],
			[MARY],
			'ruth'
		);
		expect(result.groups[0].hits.map((hit) => hit.entry_id)).toEqual(['entry-1']);
	});

	it('drops entries whose journal is not cached', () => {
		const result = searchMirror([entry({ body: 'Ruth came to tea.' })], [], 'ruth');
		expect(result.groups).toEqual([]);
	});

	it('groups by journal, naming each from the cached journals', () => {
		const result = searchMirror(
			[
				entry({ id: 'e-mary', body: 'Ruth came to tea.' }),
				entry({ id: 'e-ruth', journal_id: 'ruth-journal', body: 'Ruth wrote this herself.' })
			],
			[
				MARY,
				journal({ id: 'ruth-journal', journaler_display_name: 'Ruth', title: "Ruth's journal" })
			],
			'ruth'
		);
		expect(result.groups).toHaveLength(2);
		expect(result.groups.map((group) => group.journaler_display_name).sort()).toEqual([
			'Mary',
			'Ruth'
		]);
		expect(result.groups.map((group) => group.journal_title).sort()).toEqual([
			"Mary's journal",
			"Ruth's journal"
		]);
	});

	it('reports the device as its source and echoes the query', () => {
		const result = searchMirror([entry({ body: 'Ruth came to tea.' })], [MARY], 'ruth');
		expect(result.source).toBe('device');
		expect(result.query).toBe('ruth');
	});

	it('caps at 50 hits and says so', () => {
		const entries = Array.from({ length: 60 }, (_, index) =>
			entry({
				id: `entry-${String(index).padStart(2, '0')}`,
				body: 'Ruth came to tea.',
				created_at: `2026-07-${String((index % 28) + 1).padStart(2, '0')}T10:00:00Z`
			})
		);
		const result = searchMirror(entries, [MARY], 'ruth');
		const hits = result.groups.flatMap((group) => group.hits);
		expect(hits).toHaveLength(MAX_HITS);
		expect(result.truncated).toBe(true);
	});

	it('does not report truncation when everything fits', () => {
		const result = searchMirror([entry({ body: 'Ruth came to tea.' })], [MARY], 'ruth');
		expect(result.truncated).toBe(false);
	});

	it.each(['   ', '', '!!! ...', '<b></b>'])('returns the empty result for %p', (query) => {
		expect(searchMirror([entry({ body: 'Ruth came to tea.' })], [MARY], query)).toEqual(
			EMPTY_RESULT
		);
	});

	it('searches a query wrapped in markup for the words inside it', () => {
		// The device half of the reported bug. It failed differently from the server rather than
		// not at all: `contains` is a substring test, so the stray "b" term matched inside "Ruth"
		// and this path returned the hit the server denied — the same query, two answers,
		// depending only on whether the network was there.
		const result = searchMirror([entry({ body: 'Ruth came to tea.' })], [MARY], '<b>Ruth</b>');

		expect(result.query).toBe('Ruth');
		expect(result.groups.flatMap((group) => group.hits)).toHaveLength(1);
		// The marks are the words, not the tags: "b" is no longer a term, so nothing emphasises
		// the "b" hiding in another word.
		expect(result.groups[0].hits[0].snippet.marks).toEqual([[0, 4]]);
	});

	it('matches on the title and marks it', () => {
		const result = searchMirror(
			[entry({ title: "Ruth's wedding", body: 'A long day.' })],
			[MARY],
			'ruth'
		);
		const hit = result.groups[0].hits[0];
		expect(hit.title_marks).toEqual([[0, 4]]);
	});

	it('marks a multi-word title match as one span, not two adjacent ones', () => {
		// `highlightTerms` puts the whole typed phrase ahead of its individual terms so a
		// contiguous match like "Ruth Ellen" merges into one span in `markAll` instead of two
		// separate ones with a gap the renderer would show as two <mark> runs.
		const result = searchMirror(
			[entry({ title: "Ruth Ellen's wedding", body: 'A long day.' })],
			[MARY],
			'ruth ellen'
		);
		expect(result.groups[0].hits[0].title_marks).toEqual([[0, 10]]);
	});

	it('leaves title_marks empty when only the body matched', () => {
		const result = searchMirror(
			[entry({ title: 'A day out', body: 'Ruth came to tea.' })],
			[MARY],
			'ruth'
		);
		expect(result.groups[0].hits[0].title_marks).toEqual([]);
	});

	it('marks the snippet where the term falls', () => {
		const result = searchMirror([entry({ body: 'We saw Ruth at the fair.' })], [MARY], 'ruth');
		const { text, marks } = result.groups[0].hits[0].snippet;
		expect(marks.length).toBeGreaterThan(0);
		for (const [start, end] of marks) expect(text.slice(start, end).toLowerCase()).toBe('ruth');
	});

	it('carries no matched_names — the device seeds no life facts', () => {
		const result = searchMirror([entry({ body: 'Ruth came to tea.' })], [MARY], 'ruth');
		expect(result.groups[0].hits[0].matched_names).toEqual([]);
	});

	it('carries the memory-date quartet a result card renders from', () => {
		const result = searchMirror(
			[
				entry({
					body: 'Ruth came to tea.',
					occurred_precision: 'year',
					occurred_start: '1972-01-01',
					occurred_end: '1972-12-31',
					era_label: null
				})
			],
			[MARY],
			'ruth'
		);
		const hit = result.groups[0].hits[0];
		expect(hit.occurred_precision).toBe('year');
		expect(hit.occurred_start).toBe('1972-01-01');
		expect(hit.occurred_end).toBe('1972-12-31');
		expect(hit.era_label).toBeNull();
	});

	it('requires every word of a multi-word query, not just one', () => {
		const result = searchMirror(
			[
				entry({ id: 'both', body: 'Ruth at the wedding.' }),
				entry({ id: 'one', body: 'Ruth at the fair.' })
			],
			[MARY],
			'ruth wedding'
		);
		expect(result.groups[0].hits.map((hit) => hit.entry_id)).toEqual(['both']);
	});

	it('finds a query whose words are split across the title and the body', () => {
		const result = searchMirror(
			[entry({ title: 'The wedding', body: 'Ruth cut the cake.' })],
			[MARY],
			'wedding cake'
		);
		expect(result.groups[0].hits.map((hit) => hit.entry_id)).toEqual(['entry-1']);
	});

	it('puts a title hit above a body hit', () => {
		const result = searchMirror(
			[
				entry({ id: 'body-hit', body: 'Ruth came to tea.' }),
				entry({ id: 'title-hit', title: 'Ruth', body: 'A quiet day.' })
			],
			[MARY],
			'ruth'
		);
		expect(result.groups[0].hits.map((hit) => hit.entry_id)).toEqual(['title-hit', 'body-hit']);
	});

	it('orders groups by rank — the journal holding the strongest hit comes first', () => {
		// Insertion order into the `grouped` map is rank order: the first candidate processed
		// for a journal is what creates its bucket. A journal fixture list in the "wrong" order
		// (Ruth before Mary) must not leak into the result order once a title hit outranks it.
		const result = searchMirror(
			[
				entry({ id: 'body-hit', journal_id: 'ruth-journal', body: 'Ruth came to tea.' }),
				entry({ id: 'title-hit', title: 'Ruth', body: 'A quiet day.' })
			],
			[
				journal({ id: 'ruth-journal', journaler_display_name: 'Ruth', title: "Ruth's journal" }),
				MARY
			],
			'ruth'
		);
		expect(result.groups.map((group) => group.journal_id)).toEqual([
			'mary-journal',
			'ruth-journal'
		]);
	});

	it('treats a query with no match as no result rather than an error', () => {
		const result = searchMirror([entry({ body: 'A quiet day.' })], [MARY], 'ruth');
		expect(result).toEqual({ query: 'ruth', source: 'device', groups: [], truncated: false });
	});
});
