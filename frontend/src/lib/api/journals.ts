import { request } from '#lib/api/client.ts';

/** Mirrors `JournalOut` in backend/src/evertold/api/schemas/journals.py. */
export interface Journal {
	id: string;
	journaler_person_id: string;
	title: string;
	/** Whose journal this is. Travels with the journal because Viewers hold no person directory. */
	journaler_display_name: string;
	default_audience_id: string | null;
	cadence: 'off' | 'daily' | 'every_n_days' | 'weekly';
	cadence_n: number | null;
	timezone: string;
	created_at: string;
}

/** Mirrors `JournalAudienceOut`. Leaner than the Steward's `AdminAudience` on purpose. */
export interface JournalAudience {
	id: string;
	name: string;
}

/** Mirrors `JournalReaderOut`. */
export interface JournalReader {
	id: string;
	display_name: string;
}

export function listJournals(fetchFn?: typeof fetch): Promise<Journal[]> {
	return request<Journal[]>('/journals', { fetchFn });
}

/**
 * The groups the Journaler can share an entry with.
 *
 * Not `listAudiences` from `#lib/api/admin.ts` — every `/admin` route is Steward-only, so
 * the Journaler would get a 403 from their own visibility picker.
 */
export function listJournalAudiences(
	journalId: string,
	fetchFn?: typeof fetch
): Promise<JournalAudience[]> {
	return request<JournalAudience[]>(`/journals/${journalId}/audiences`, { fetchFn });
}

/** The individual people the Journaler can share an entry with. */
export function listJournalReaders(
	journalId: string,
	fetchFn?: typeof fetch
): Promise<JournalReader[]> {
	return request<JournalReader[]>(`/journals/${journalId}/readers`, { fetchFn });
}
