import { request } from '#lib/api/client.ts';

export type LifeFactKind = 'person' | 'place' | 'event' | 'freeform';
export type Relation = 'sibling' | 'child' | 'spouse' | 'parent' | 'friend' | 'pet' | 'other';
export type LifeFactStatus = 'confirmed' | 'suggested';

/** Mirrors `LifeFactOut` in backend/src/evertold/api/schemas/facts.py. */
export interface LifeFact {
	id: string;
	journal_id: string;
	kind: LifeFactKind;
	role: string | null;
	relation: Relation | null;
	name: string;
	birth_year: number | null;
	death_year: number | null;
	start_year: number | null;
	end_year: number | null;
	details: Record<string, unknown>;
	status: LifeFactStatus;
	suggested_by_person_id: string | null;
	created_at: string;
	updated_at: string;
	deleted_at: string | null;
	rev: number;
}

/**
 * Mirrors `LifeFactCreate`. A singleton `role` upserts the existing holder rather than
 * minting a second one — the same rule the offline `saveFact` facade relies on.
 */
export interface LifeFactInput {
	kind: LifeFactKind;
	name: string;
	role?: string | null;
	relation?: Relation | null;
	birth_year?: number | null;
	death_year?: number | null;
	start_year?: number | null;
	end_year?: number | null;
	details?: Record<string, unknown>;
}

// The Steward's online-only REST surface. The offline mirror-and-outbox facade lives in
// `#lib/sync/facts` (the Journaler's path); the Steward's panel is admin-scoped and online.

export function listJournalFacts(journalId: string): Promise<LifeFact[]> {
	return request<LifeFact[]>(`/admin/journals/${journalId}/facts`);
}

export function saveJournalFact(journalId: string, input: LifeFactInput): Promise<LifeFact> {
	return request<LifeFact>(`/admin/journals/${journalId}/facts`, { method: 'POST', body: input });
}

/**
 * Correct one existing fact. Set-only: whatever is sent is what changes.
 *
 * `saveJournalFact` cannot do this job for a collection member — a POST with a `relation`
 * mints a *second* sibling rather than renaming the one that is there (only a singleton `role`
 * upserts). Renaming Ruth to Ruth Ann is a PATCH.
 */
export function patchJournalFact(factId: string, input: LifeFactPatch): Promise<LifeFact> {
	return request<LifeFact>(`/admin/facts/${factId}`, { method: 'PATCH', body: input });
}

/** Mirrors `LifeFactPatch`. Every field optional: "not sent" and "set to null" differ. */
export type LifeFactPatch = Partial<LifeFactInput>;

export function confirmFact(factId: string): Promise<LifeFact> {
	return request<LifeFact>(`/admin/facts/${factId}/confirm`, { method: 'POST' });
}

export function trashFact(factId: string): Promise<LifeFact> {
	return request<LifeFact>(`/admin/facts/${factId}/trash`, { method: 'POST' });
}
