import type { MirrorPrompt } from '#lib/sync/db.ts';
import { strings } from '#lib/strings.ts';

/**
 * The family's questions, as the family reads them.
 *
 * Sibling of `viewer/asks.ts`: this module chooses which sentence applies to a mirrored prompt,
 * it never authors one and it never decides who may see anything. `sync/mirror.ts` has already
 * filtered to rows this reader holds, and the server decided that.
 */

export interface FamilyQuestion {
	id: string;
	text: string;
	/** Who asked, or null when no name reached this device yet (an ack has not landed). */
	askerName: string | null;
	/** The one-line status under the question. */
	status: string;
	answered: boolean;
}

/**
 * `answered` is read from the prompt's own state, not from an entry lookup.
 *
 * Deliberately: whether *this* reader may open the answer is a different question with a
 * different answer per person, and `list_asks` is the only path that resolves it — for the
 * asker alone. Saying "answered" without offering a link is the honest thing this list can say:
 * it never claims an entry exists that the reader cannot open, and it never hides that the
 * question was dealt with.
 */
export function familyQuestion(prompt: MirrorPrompt, journalerName: string): FamilyQuestion {
	const answered = prompt.state === 'answered';
	return {
		id: prompt.id,
		text: prompt.rendered_text,
		askerName: prompt.author_display_name,
		status: answered
			? strings.viewer.familyQuestionAnswered(journalerName)
			: strings.viewer.familyQuestionWaiting,
		answered
	};
}

export function familyQuestions(prompts: MirrorPrompt[], journalerName: string): FamilyQuestion[] {
	return prompts.map((prompt) => familyQuestion(prompt, journalerName));
}
