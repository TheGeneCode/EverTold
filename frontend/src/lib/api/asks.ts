import { request } from '#lib/api/client.ts';
import type { Page } from '#lib/api/page.ts';
import type { Prompt, PromptSource, PromptState } from '#lib/api/prompts.ts';

/** Mirrors `AskOut` in backend/src/evertold/api/schemas/prompts.py. */
export interface Ask {
	id: string;
	journal_id: string;
	journal_title: string;
	journaler_display_name: string;
	rendered_text: string;
	source: PromptSource;
	state: PromptState;
	about_entry_id: string | null;
	answered: boolean;
	answer_entry_id: string | null;
	answer_entry_title: string | null;
	created_at: string;
}

/** Ask the Journaler something. `aboutEntryId` is what makes it a follow-up. */
export function askQuestion(
	journalId: string,
	text: string,
	aboutEntryId: string | null = null
): Promise<Prompt> {
	return request<Prompt>(`/journals/${journalId}/asks`, {
		method: 'POST',
		body: { text, about_entry_id: aboutEntryId }
	});
}

/**
 * What became of everything the caller asked. Answers appear only when readable. Returns a
 * `Page` — the caller reads `.items`.
 */
export function listAsks(fetchFn?: typeof fetch): Promise<Page<Ask>> {
	return request<Page<Ask>>('/asks', { fetchFn });
}
