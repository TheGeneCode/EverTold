import { ApiError } from '#lib/api/client.ts';
import { searchEntries } from '#lib/api/search.ts';
import { stripMarkup, terms } from '#lib/search/highlight.ts';
import { searchThisDevice } from '#lib/search/local.ts';
import { EMPTY_RESULT, type SearchResult } from '#lib/search/types.ts';

/**
 * The longest query the server will accept (`MAX_QUERY_LEN` in `evertold/api/search.py`).
 * Clamped here rather than sent: 201 characters is a 422, and a pasted paragraph turning into
 * a failed request is a worse answer than searching the first two hundred characters of it.
 */
export const MAX_QUERY_LEN = 200;

/**
 * The first `MAX_QUERY_LEN` characters of what is actually searchable, counted the way the
 * server counts them.
 *
 * Markup is stripped *before* the count, not after. Clamping the raw text first can land the
 * cut mid-tag — `<b` with its closing `>` beyond the 200th character — and an unclosed tag is
 * not markup by `without_markup`'s own rule: its letters survive into a token, and a stray
 * mandatory "b" is the exact bug this module exists to prevent, reintroduced at the query's
 * length boundary instead of by a pasted `<b>`. Stripping first also means the two hundred
 * characters are spent on words a person typed, not on tag noise.
 *
 * By code point, not by `slice`: Pydantic's `max_length` counts Python code points, and a
 * UTF-16 `slice` would both disagree with that and be able to cut an emoji in half — leaving
 * an unpaired surrogate that `encodeURIComponent` refuses outright. Spreading the string
 * iterates whole code points, so a 🎂 either survives or is dropped, never halved.
 */
function clamp(query: string): string {
	return [...stripMarkup(query)].slice(0, MAX_QUERY_LEN).join('');
}

/**
 * Search the server, and fall back to this device when it cannot be reached.
 *
 * Server first, not mirror first. Revocation does not tombstone — removing somebody from an
 * audience changes no entry's `rev`, so an incremental pull revisits nothing and an
 * already-open device keeps stale mirror rows until the next cursor-0 re-mirror. Device
 * results can therefore include a memory that is no longer shared with this reader. Fresh
 * results whenever they exist; stale ones only when there is nothing better; and `source`
 * always says which, so the chip can too.
 *
 * Every failure is a fallback, not an error — `ApiError` covers offline (status 0) and 5xx
 * alike, and both mean the same thing to somebody looking for a memory. A 401 is the one
 * exception: it is re-thrown, because a signed-out person searching their mirror would be
 * shown results the app can no longer vouch for.
 */
export async function runSearch(query: string): Promise<SearchResult> {
	const clamped = clamp(query);
	if (terms(clamped).length === 0) return EMPTY_RESULT;
	try {
		return await searchEntries(clamped);
	} catch (error) {
		if (error instanceof ApiError && error.status === 401) throw error;
		return searchThisDevice(clamped);
	}
}
