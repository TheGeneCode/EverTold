import type { Prompt } from '$lib/api/prompts';
import { strings } from '$lib/strings';

/**
 * Pure display logic for the Journaler's "My questions" list, in the same shape as
 * `entryDisplay.ts`: these functions choose which copy applies, they never author it.
 */

/**
 * Where a waiting question came from, in the writer's terms.
 *
 * Only two answers in v1, because only two matter to the person being asked: the app
 * suggested it, or someone in their family did. `custom` and `followup` are both the latter
 * — a follow-up *is* a family member asking. This is the fallback for the cases
 * `promptAttribution` cannot answer, where no name reached us.
 */
export function promptSourceLabel(prompt: Prompt): string {
	return prompt.source === 'reservoir' ? strings.prompts.fromLibrary : strings.prompts.fromFamily;
}

/**
 * Who asked this, by name — "From Ruth" — or null when nobody in particular did.
 *
 * Supersedes nothing: `promptSourceLabel` still answers "the app or my family?" for the cases
 * where a name is unavailable (a Steward-composed question carries the Steward's id, and an
 * offline-composed row has not been named by the server yet). This is the warmer, more
 * specific line, shown whenever the server has told us a name.
 */
export function promptAttribution(prompt: Prompt): string | null {
	return prompt.author_display_name === null
		? null
		: strings.prompts.fromPerson(prompt.author_display_name);
}

/**
 * A note under a waiting question, or none.
 *
 * A snoozed question sits in the same list as the rest — hiding it would make "Save for
 * later" look like "delete" — so it says why it is there rather than looking like a question
 * that was never offered.
 */
export function promptStatusNote(prompt: Prompt): string | null {
	return prompt.state === 'snoozed' ? strings.prompts.savedForLaterNote : null;
}
