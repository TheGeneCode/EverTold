import { request } from '#lib/api/client.ts';
import type { Journal } from '#lib/api/journals.ts';
import type { Page } from '#lib/api/page.ts';
import type { FanoutComposeResult, Prompt, PromptPreview } from '#lib/api/prompts.ts';

// Re-exported rather than redeclared: the admin routes are twins of the Journaler ones and
// return the identical shapes, so one definition must serve both or they will drift.
export type { FanoutComposeResult, FanoutInstance, PromptPreview } from '#lib/api/prompts.ts';

/**
 * The Steward's online-only view of a journal's question pile.
 *
 * Deliberately **not** routed through `#lib/sync/prompts.ts`: the offline outbox pushes as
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
 * `listJournals` from `#lib/api/journals.ts` cannot answer this: it is scoped to journals the
 * caller writes or has been granted, and a Steward is neither.
 */
export function getJournal(journalId: string, fetchFn?: typeof fetch): Promise<Journal> {
	return request<Journal>(`/admin/journals/${journalId}`, { fetchFn });
}

export function listJournalPrompts(
	journalId: string,
	options: { limit?: number; offset?: number } = {},
	fetchFn?: typeof fetch
): Promise<Page<Prompt>> {
	const params = new URLSearchParams();
	if (options.limit !== undefined) params.set('limit', String(options.limit));
	if (options.offset !== undefined) params.set('offset', String(options.offset));
	const query = params.toString();
	return request<Page<Prompt>>(`/admin/journals/${journalId}/prompts${query ? `?${query}` : ''}`, {
		fetchFn
	});
}

export function composeJournalPrompt(journalId: string, text: string): Promise<Prompt> {
	return request<Prompt>(`/admin/journals/${journalId}/prompts`, {
		method: 'POST',
		body: { text }
	});
}

/** One Steward question to several Journalers' journals; they share a `telling_group_id`. */
export function composeSharedQuestion(
	journalIds: string[],
	text: string
): Promise<{ prompts: Prompt[] }> {
	return request<{ prompts: Prompt[] }>('/admin/shared-questions', {
		method: 'POST',
		body: { text, journal_ids: journalIds }
	});
}

/**
 * Preview what a template would queue into this journal's pile. Writes nothing, so it is
 * safe behind a keystroke debounce.
 */
export function previewJournalPrompt(
	journalId: string,
	templateText: string
): Promise<PromptPreview> {
	return request<PromptPreview>(`/admin/journals/${journalId}/prompts/preview`, {
		method: 'POST',
		body: { template_text: templateText }
	});
}

/** Queue one question per collection member — all of them, or none. Online-only by design. */
export function composeJournalFanout(
	journalId: string,
	templateText: string
): Promise<FanoutComposeResult> {
	return request<FanoutComposeResult>(`/admin/journals/${journalId}/prompts/fanout`, {
		method: 'POST',
		body: { template_text: templateText }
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
