import { request } from '#lib/api/client.ts';
import type { SearchResult } from '#lib/search/types.ts';

/**
 * Everything the caller may read that matches `query`, from the server.
 *
 * No mapping layer: `SearchResult` is `SearchOut` field-for-field, so the parsed body is
 * already the shape the components render. The response arrives with `source: 'server'`
 * stamped by the backend rather than added here — one place decides, and it is the one that
 * knows the answer is current.
 */
export function searchEntries(query: string, fetchFn?: typeof fetch): Promise<SearchResult> {
	return request<SearchResult>(`/search?q=${encodeURIComponent(query)}`, { fetchFn });
}
