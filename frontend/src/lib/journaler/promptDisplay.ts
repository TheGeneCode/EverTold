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
 * — a follow-up *is* a family member asking. Naming the individual asker needs
 * `author_person_id` on the wire, which lands with the Viewer surfaces in phase 8.
 */
export function promptSourceLabel(prompt: Prompt): string {
	return prompt.source === 'reservoir' ? strings.prompts.fromLibrary : strings.prompts.fromFamily;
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
