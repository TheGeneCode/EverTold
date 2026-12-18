import type { Visibility } from '#lib/api/entries.ts';
import type { Prompt } from '#lib/api/prompts.ts';
import { strings } from '#lib/strings.ts';

/**
 * What the composer should say about who will read this answer, and what it should start at.
 *
 * The *server* is the authority — `journals/answer_audience.py` derives the real audience on
 * create, and this module never decides anything the server does not. It exists so the sentence
 * on screen is right from the first keystroke and right with no signal, which is the only way an
 * elder can be told before they write rather than after they save.
 */

export interface AnswerAudience {
	/** What `createEntry` should seed, or null to leave the choice to the server's default. */
	visibility: Visibility | null;
	/** The plain sentence above the save button, or null when there is nothing unusual to say. */
	notice: string | null;
	/**
	 * Who a `custom` narrowing shares with, or null when there is no narrowing.
	 *
	 * Lets `VisibilityOverride.svelte` pre-tick the asker the first time its picker opens on a
	 * freshly narrowed answer, since the entry API has no general share list to read that back
	 * from (VisibilityOverride.svelte's own `customMode` comment) — see
	 * a possible future share-list endpoint.
	 */
	sharePersonId: string | null;
}

export const OPEN: AnswerAudience = { visibility: null, notice: null, sharePersonId: null };

/**
 * `prompt` is the mirrored question being answered, or null when this entry answers nothing.
 * `journalerPersonId` is who owns this journal — a question somebody asked of *themselves*
 * narrows nothing, because the writer is already the audience.
 */
export function answerAudienceFor(
	prompt: Prompt | null,
	journalerPersonId: string | null
): AnswerAudience {
	if (prompt === null || prompt.visibility !== 'private') return OPEN;
	if (prompt.author_person_id === null) return OPEN;
	if (prompt.author_person_id === journalerPersonId) return OPEN;
	// A Steward's `compose_custom` question is administrative, not a family member asking in
	// confidence, and a Steward typically holds no `Grant` on the journal they administer —
	// narrowing to them would produce a share nobody but the Journaler can read. Mirrors
	// `journals/answer_audience.py::audience_for_answer`'s same check.
	if (prompt.author_is_steward) return OPEN;
	return {
		visibility: 'custom',
		notice: strings.publish.answerPrivateNotice(
			prompt.author_display_name ?? strings.publish.answerPrivateSomebody
		),
		sharePersonId: prompt.author_person_id
	};
}
