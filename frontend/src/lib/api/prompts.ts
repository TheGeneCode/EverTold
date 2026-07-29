import { request } from '$lib/api/client';

export type PromptSource = 'reservoir' | 'custom' | 'followup';
// `template` is phase 5's fan-out parent state; modelled here first so the client never
// pulls an unmodelled state before that phase's server value lands.
export type PromptState = 'pile' | 'offered' | 'answered' | 'skipped' | 'snoozed' | 'template';

/** Mirrors `PromptOut` in backend/src/evertold/api/schemas.py. */
export interface Prompt {
	id: string;
	journal_id: string;
	source: PromptSource;
	template_text: string;
	rendered_text: string;
	category: string | null;
	state: PromptState;
	snooze_until: string | null;
	offered_at: string | null;
	position: number;
	about_entry_id: string | null;
	reservoir_prompt_id: string | null;
	created_at: string;
	updated_at: string;
	deleted_at: string | null;
	rev: number;
}

export function getToday(journalId: string): Promise<Prompt | null> {
	return request<Prompt | null>(`/journals/${journalId}/prompts/today`);
}

export function drawPrompt(journalId: string, shuffle = false): Promise<Prompt> {
	return request<Prompt>(`/journals/${journalId}/prompts/draw`, {
		method: 'POST',
		body: { shuffle }
	});
}
