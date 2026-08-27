/**
 * One page of a bounded REST list.
 *
 * Mirrors `Page` in `backend/src/evertold/paging.py`. `has_more` is a fact the server states
 * rather than something a caller infers from a full page: a list that happens to hold exactly
 * one page and a list holding forty are indistinguishable under that inference, and a screen
 * guessing wrong stops at an arbitrary row without saying so.
 */
export interface Page<T> {
	items: T[];
	has_more: boolean;
	/** The `offset` that fetches the next page; null when this page is the last one. */
	next_offset: number | null;
}
