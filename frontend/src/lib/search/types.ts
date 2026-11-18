/**
 * One result shape for both sources.
 *
 * The field names match `SearchOut` in `backend/src/evertold/api/schemas/search.py` exactly, so
 * `#lib/api/search.ts` returns the parsed body unmapped. The offline path in `local.ts`
 * constructs the same object, which is what lets one component render either.
 */
import type { OccurredPrecision } from '#lib/api/entries.ts';

/** Half-open `[start, end)` character offsets. Sorted, non-overlapping. */
export type Mark = readonly [number, number];

export interface Snippet {
	readonly text: string;
	readonly marks: readonly Mark[];
}

export interface SearchHit {
	readonly entry_id: string;
	readonly journal_id: string;
	readonly title: string | null;
	readonly title_marks: readonly Mark[];
	readonly snippet: Snippet;
	/** Life-fact names that put this entry here. Empty for an ordinary text match. */
	readonly matched_names: readonly string[];
	readonly status: 'draft' | 'published';
	readonly occurred_precision: OccurredPrecision;
	readonly occurred_start: string | null;
	readonly occurred_end: string | null;
	readonly era_label: string | null;
	readonly created_at: string;
}

export interface SearchGroup {
	readonly journal_id: string;
	readonly journal_title: string;
	readonly journaler_display_name: string;
	readonly hits: readonly SearchHit[];
}

/**
 * `source` is not decoration. Server results are current; device results come from a mirror
 * that a revoked grant does not tombstone — no entry's `rev` changes, so an incremental pull
 * revisits nothing and stale rows survive until the next cursor-0 re-mirror. The chip that
 * reads this field is how the app stays honest about which one the reader is looking at.
 */
export interface SearchResult {
	/**
	 * The query that was actually searched: trimmed, with tag-shaped runs stripped
	 * (`stripMarkup`). Both sources set it the same way, so the screen can name the words it
	 * really looked for rather than the ones it ignored. Empty on `EMPTY_RESULT`.
	 */
	readonly query: string;
	readonly source: 'server' | 'device';
	readonly groups: readonly SearchGroup[];
	readonly truncated: boolean;
}

/**
 * Nothing matched, or nothing was asked.
 *
 * `source: 'server'` on a result with no groups is not a claim that the server answered — it
 * is the absence of a claim. The chip exists to qualify results a reader is looking at, and
 * an empty set has none to qualify, so both paths return this same value rather than each
 * inventing an empty of their own.
 */
export const EMPTY_RESULT: SearchResult = {
	query: '',
	source: 'server',
	groups: [],
	truncated: false
};
