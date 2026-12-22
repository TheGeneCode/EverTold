import type { Prompt } from '#lib/api/prompts.ts';
import { strings } from '#lib/strings.ts';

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

/** "Grandpa and Ruth were asked this too.", or none when the question went to nobody else. */
export function promptAlsoAskedNote(prompt: Prompt): string | null {
	const names = prompt.also_asked_names;
	return names && names.length > 0 ? strings.tellings.alsoAsked(names) : null;
}

/**
 * A note under a waiting question saying it was asked in confidence, or none.
 *
 * Only for a question somebody else asked privately — a reservoir draw and the writer's own
 * question have no second party to be private from. This is what stops "just between you and
 * Ruth" being a surprise the writer only meets on the composer.
 */
export function promptPrivacyNote(prompt: Prompt): string | null {
	if (prompt.visibility !== 'private') return null;
	if (prompt.author_display_name === null) return null;
	return strings.prompts.askedPrivately(prompt.author_display_name);
}
