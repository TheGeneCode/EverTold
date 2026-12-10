import { request, requestForm } from '#lib/api/client.ts';

export type TranscriptStatus = 'none' | 'pending' | 'done' | 'failed';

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
	transcript: string | null;
	transcript_status: TranscriptStatus;
	transcript_source: 'machine' | 'journaler' | null;
	created_at: string;
	updated_at: string;
}

/** Live attachments of one kind, in the Journaler's order. Legacy mirror rows may lack the array. */
export function attachmentsOfKind(
	entry: { attachments?: Attachment[] | null },
	kind: Attachment['kind']
): Attachment[] {
	return (entry.attachments ?? [])
		.filter((a) => a.kind === kind)
		.sort((a, b) => a.position - b.position || a.created_at.localeCompare(b.created_at));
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

/**
 * Uploads a file to an entry. `attachmentId` is minted by the client so a retried upload
 * (an outbox replay after a dropped response) is idempotent server-side.
 */
export function uploadAttachment(
	entryId: string,
	input: {
		attachmentId: string;
		blob: Blob;
		filename: string;
		durationMs?: number | null;
		width?: number | null;
		height?: number | null;
	},
	fetchFn?: typeof fetch
): Promise<Attachment> {
	const form = new FormData();
	form.append('file', input.blob, input.filename);
	form.append('attachment_id', input.attachmentId);
	if (input.durationMs != null) {
		form.append('duration_ms', String(Math.max(1, Math.round(input.durationMs))));
	}
	// A size is only useful as a pair, so one side alone is not sent.
	if (input.width != null && input.height != null) {
		form.append('width', String(Math.round(input.width)));
		form.append('height', String(Math.round(input.height)));
	}
	return requestForm<Attachment>(
		`/entries/${encodeURIComponent(entryId)}/attachments`,
		form,
		fetchFn
	);
}

/** The Journaler writes (or, with `null`, clears) the words themselves. */
export function setTranscript(
	attachmentId: string,
	transcript: string | null
): Promise<Attachment> {
	return request<Attachment>(`/attachments/${encodeURIComponent(attachmentId)}/transcript`, {
		method: 'PUT',
		body: { transcript }
	});
}

/** Queue a recording for another go at writing it down. */
export function retryTranscription(attachmentId: string): Promise<Attachment> {
	return request<Attachment>(`/attachments/${encodeURIComponent(attachmentId)}/transcribe`, {
		method: 'POST'
	});
}

/** The Journaler's words about a photo; `null` or blank clears them. */
export function setCaption(attachmentId: string, caption: string | null): Promise<Attachment> {
	const trimmed = caption?.trim() ?? '';
	return request<Attachment>(`/attachments/${encodeURIComponent(attachmentId)}/caption`, {
		method: 'PUT',
		body: { caption: trimmed === '' ? null : trimmed }
	});
}

/** Undo a removal (the 30-day trash). */
export function restoreAttachment(attachmentId: string): Promise<Attachment> {
	return request<Attachment>(`/attachments/${encodeURIComponent(attachmentId)}/restore`, {
		method: 'POST'
	});
}

/** Soft-delete (30-day trash). */
export function trashAttachment(attachmentId: string): Promise<Attachment> {
	return request<Attachment>(`/attachments/${encodeURIComponent(attachmentId)}/trash`, {
		method: 'POST'
	});
}
