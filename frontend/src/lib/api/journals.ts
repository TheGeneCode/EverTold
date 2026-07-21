import { request } from '$lib/api/client';

/** Mirrors `JournalOut` in backend/src/evertold/api/schemas.py. */
export interface Journal {
	id: string;
	journaler_person_id: string;
	title: string;
	default_audience_id: string | null;
	cadence: 'off' | 'daily' | 'every_n_days' | 'weekly';
	cadence_n: number | null;
	timezone: string;
	created_at: string;
}

export function listJournals(fetchFn?: typeof fetch): Promise<Journal[]> {
	return request<Journal[]>('/journals', { fetchFn });
}
