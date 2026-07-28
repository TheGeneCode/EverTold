import { request } from '$lib/api/client';
import type { Journal } from '$lib/api/journals';
import type { Prompt } from '$lib/api/prompts';

/**
 * The Steward's online-only view of a journal's question pile.
 *
 * Deliberately **not** routed through `$lib/sync/prompts.ts`: the offline outbox pushes as
 * the signed-in person, and the sync push path is journaler-only, so a Steward's write into
 * someone else's journal would be rejected there. A Steward administers from a connected
 * device, so plain REST is the honest shape — the offline story belongs to the elder.
 */

/** How often a journal surfaces a question. Mirrors `CadenceUpdate` on the server. */
export interface CadenceSettings {
	cadence: Journal['cadence'];
	cadence_n: number | null;
	timezone: string;
}

/**
 * One journal's settings, for the cadence control's current value.
 *
 * `listJournals` from `$lib/api/journals.ts` cannot answer this: it is scoped to journals the
 * caller writes or has been granted, and a Steward is neither.
 */
export function getJournal(journalId: string, fetchFn?: typeof fetch): Promise<Journal> {
	return request<Journal>(`/admin/journals/${journalId}`, { fetchFn });
}

export function listJournalPrompts(journalId: string, fetchFn?: typeof fetch): Promise<Prompt[]> {
	return request<Prompt[]>(`/admin/journals/${journalId}/prompts`, { fetchFn });
}

export function composeJournalPrompt(journalId: string, text: string): Promise<Prompt> {
	return request<Prompt>(`/admin/journals/${journalId}/prompts`, {
		method: 'POST',
		body: { text }
	});
}

export function reorderPrompt(promptId: string, position: number): Promise<Prompt> {
	return request<Prompt>(`/admin/prompts/${promptId}`, {
		method: 'PATCH',
		body: { position }
	});
}

/** Soft delete into the 30-day trash — idempotent, and never a hard delete. */
export function retirePrompt(promptId: string): Promise<Prompt> {
	return request<Prompt>(`/admin/prompts/${promptId}/retire`, { method: 'POST' });
}

export function setCadence(journalId: string, settings: CadenceSettings): Promise<Journal> {
	return request<Journal>(`/admin/journals/${journalId}/cadence`, {
		method: 'PATCH',
		body: settings
	});
}
