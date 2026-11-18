/** Mirrors `AttachmentOut` in backend/src/evertold/api/schemas/attachments.py. */
export interface Attachment {
	id: string;
	entry_id: string;
	kind: 'photo' | 'audio';
	mime: string;
	sha256: string;
	size_bytes: number;
	original_filename: string | null;
	caption: string | null;
	position: number;
	width: number | null;
	height: number | null;
	duration_ms: number | null;
	created_at: string;
	updated_at: string;
}

/**
 * Where the bytes live.
 *
 * A plain URL, deliberately not a `request()` call. It is handed straight to `<img src>` or
 * `<audio src>`, which means the browser does the fetch: the same-origin session cookie rides
 * along exactly as it does for every other API call, the response is cached by the ordinary
 * HTTP cache (the server sends `immutable`, which is honest because the URL names a row whose
 * content can never change), and `<audio>` can issue Range requests to seek. Fetching this
 * through `request()` and wrapping it in `URL.createObjectURL` would throw away all three and
 * hold a family's photograph in JS memory.
 *
 * The bytes are NEVER written to Dexie or to the service-worker cache — see
 * `#lib/sync/db.ts` and `src/service-worker.ts`. The mirror is a cache of rows.
 */
export function attachmentBlobUrl(attachmentId: string): string {
	return `/api/attachments/${encodeURIComponent(attachmentId)}/blob`;
}
