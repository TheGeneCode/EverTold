import type { SearchGroup, SearchHit, SearchResult } from '#lib/search/types.ts';

/**
 * Shared fixtures for the search specs.
 *
 * Mirrors `#lib/sync/test-helpers.ts`: a wire-shaped default for each shape, override only
 * what the assertion cares about.
 */

/** A wire-shaped hit with sane defaults; override only what the assertion cares about. */
export function makeHit(overrides: Partial<SearchHit> = {}): SearchHit {
	return {
		entry_id: 'entry-1',
		journal_id: 'journal-1',
		title: "Ruth's wedding",
		title_marks: [],
		snippet: { text: 'We saw Ruth at the fair.', marks: [[7, 11]] },
		matched_names: [],
		status: 'published',
		occurred_precision: 'year',
		occurred_start: '1972-01-01',
		occurred_end: null,
		era_label: null,
		created_at: '2026-01-01T00:00:00Z',
		...overrides
	};
}

/** A wire-shaped group with sane defaults; override only what the assertion cares about. */
export function makeGroup(overrides: Partial<SearchGroup> = {}): SearchGroup {
	return {
		journal_id: 'journal-1',
		journal_title: "Mary's journal",
		journaler_display_name: 'Mary',
		hits: [makeHit()],
		...overrides
	};
}

/** A wire-shaped result with sane defaults; override only what the assertion cares about. */
export function makeResult(overrides: Partial<SearchResult> = {}): SearchResult {
	return {
		query: 'ruth',
		source: 'server',
		groups: [makeGroup()],
		truncated: false,
		...overrides
	};
}
