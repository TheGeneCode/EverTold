import { request } from '#lib/api/client.ts';
import type { Attachment } from '#lib/api/attachments.ts';
import type { Page } from '#lib/api/page.ts';

export type EntryStatus = 'draft' | 'published';
export type Visibility = 'standing' | 'private' | 'custom';
export type OccurredPrecision = 'exact' | 'year' | 'range' | 'era' | 'unknown';

/** Mirrors `EntryOut` in backend/src/evertold/api/schemas/entries.py. */
export interface Entry {
	id: string;
	journal_id: string;
	title: string | null;
	body: string;
	status: EntryStatus;
	visibility: Visibility;
	occurred_precision: OccurredPrecision;
	occurred_start: string | null;
	occurred_end: string | null;
	era_label: string | null;
	answered_prompt_id: string | null;
	/**
	 * The finished question this entry answers, or null. Denormalised by the server because a
	 * Viewer mirrors no prompt rows — this is the only way the reading view can show the
	 * question as context.
	 */
	answered_prompt_text: string | null;
	conflict_of_entry_id: string | null;
	/** Metadata only — fetch bytes lazily via `#lib/api/attachments.ts::attachmentBlobUrl`. */
	attachments: Attachment[];
	/**
	 * Who a `custom` entry is shared with: audience ids and directly-shared person ids. Writer-only:
	 * the server sends `null` to anyone who does not write this journal (`api/entry_out.py`).
	 * Optional because mirror rows pulled before the field existed lack it. `sync/db.ts` version(11)
	 * re-pulls them once.
	 */
	audience_ids?: string[] | null;
	person_ids?: string[] | null;
	/** Shared-question link (server-set, never written by the client). See lib/tellings.ts. */
	telling_group_id?: string | null;
	created_at: string;
	updated_at: string;
	deleted_at: string | null;
	rev: number;
}

/** Mirrors `EntryCreate`. Every field is optional; the server defaults the rest. */
export interface EntryDraft {
	title?: string | null;
	body?: string;
	visibility?: Visibility;
	occurred_precision?: OccurredPrecision;
	occurred_start?: string | null;
	occurred_end?: string | null;
	era_label?: string | null;
	/** Set only on create — a link is minted once and never patched. */
	answered_prompt_id?: string | null;
}

/**
 * Mirrors `EntryPatch`. Omitting a key means "leave alone" — the backend uses
 * `exclude_unset`, so never send a key you do not intend to change. `body` and
 * `occurred_precision` reject explicit null server-side.
 */
export type EntryPatchBody = EntryDraft;

export type ListOrder = 'occurred' | 'written';

export function createEntry(journalId: string, draft: EntryDraft): Promise<Entry> {
	return request<Entry>(`/journals/${journalId}/entries`, { method: 'POST', body: draft });
}

/**
 * No production caller today — both journal screens read the offline mirror
 * (`#lib/sync/entries.ts`), not this endpoint. Kept honest for a future one: the server returns
 * a `Page`, and a caller that treated it as a bare array would silently render `{items, ...}`.
 */
export function listEntries(
	journalId: string,
	options: {
		status?: 'draft' | 'published' | 'trashed';
		order?: ListOrder;
		limit?: number;
		offset?: number;
	} = {}
): Promise<Page<Entry>> {
	const params = new URLSearchParams();
	if (options.status) params.set('status', options.status);
	if (options.order) params.set('order', options.order);
	if (options.limit !== undefined) params.set('limit', String(options.limit));
	if (options.offset !== undefined) params.set('offset', String(options.offset));
	const query = params.toString();
	return request<Page<Entry>>(`/journals/${journalId}/entries${query ? `?${query}` : ''}`);
}

export function getEntry(entryId: string): Promise<Entry> {
	return request<Entry>(`/entries/${entryId}`);
}

export function patchEntry(entryId: string, patch: EntryPatchBody): Promise<Entry> {
	return request<Entry>(`/entries/${entryId}`, { method: 'PATCH', body: patch });
}

export function publishEntry(entryId: string): Promise<Entry> {
	return request<Entry>(`/entries/${entryId}/publish`, { method: 'POST' });
}

export function setVisibility(
	entryId: string,
	visibility: Visibility,
	targets: { audience_ids?: string[]; person_ids?: string[] } = {}
): Promise<Entry> {
	return request<Entry>(`/entries/${entryId}/visibility`, {
		method: 'PUT',
		body: {
			visibility,
			audience_ids: targets.audience_ids ?? [],
			person_ids: targets.person_ids ?? []
		}
	});
}

export function trashEntry(entryId: string): Promise<Entry> {
	return request<Entry>(`/entries/${entryId}/trash`, { method: 'POST' });
}

export function restoreEntry(entryId: string): Promise<Entry> {
	return request<Entry>(`/entries/${entryId}/restore`, { method: 'POST' });
}
