import type { MirrorReaction } from '$lib/sync/db';
import { strings } from '$lib/strings';

/**
 * Turning reactions into sentences a Journaler can read.
 *
 * The rule this module exists to enforce: **a Journaler is never shown a bare emoji.** An
 * 80-year-old handed "❤️❤️🚲 · 3" has been given a puzzle, not evidence that their family read
 * them. So a reaction reaches them as "Jill sent a heart ❤️ and a hug 🫂" — a name, an English
 * word, and the emoji as decoration beside it. The Viewer who chose the emoji still gets the
 * compact bar; this side is where the words matter.
 *
 * `label` is server-derived and mirrored (`Reaction.label`), which is what lets this run with
 * no signal. A null label means the emoji has no single Unicode name — a family ZWJ sequence —
 * and degrades to "something" rather than to a blank.
 */

export interface ReactionSentence {
	/** Stable key for the `{#each}`. */
	personId: string;
	/** The finished line, e.g. "Jill sent a heart ❤️ and a hug 🫂". */
	text: string;
	/** ISO timestamp of this person's most recent reaction — what the list is ordered by. */
	at: string;
}

/** How many recent entries Home's "family has been reading" section shows, at most. */
export const HOME_LIMIT = 3;

/** "a heart ❤️" — or "something 👨‍👩‍👧" when the emoji has no name. */
function gift(row: MirrorReaction): string {
	return `${row.label ?? strings.reactions.unnamed} ${row.emoji}`;
}

/**
 * One line per person, newest reactor first, each person's own reactions oldest first.
 *
 * Grouped by person rather than one line per reaction because "Jill sent a heart and a hug" is
 * one fact about one person; three lines would be a log.
 */
export function reactionSentences(rows: MirrorReaction[]): ReactionSentence[] {
	const byPerson = new Map<string, MirrorReaction[]>();
	for (const row of rows) {
		const bucket = byPerson.get(row.person_id);
		if (bucket === undefined) byPerson.set(row.person_id, [row]);
		else bucket.push(row);
	}

	const sentences: ReactionSentence[] = [];
	for (const [personId, group] of byPerson) {
		const ordered = [...group].sort((a, b) => a.created_at.localeCompare(b.created_at));
		// A reactor whose display name has not arrived yet (an optimistic row from this very
		// device, or a pull that has not caught up) is named by the copy layer rather than left
		// blank — "Someone sent a heart" is still true and still warm.
		const name = ordered[0].person_display_name ?? strings.reactions.someone;
		const at = ordered.reduce(
			(latest, row) => (row.created_at > latest ? row.created_at : latest),
			ordered[0].created_at
		);
		sentences.push({
			personId,
			text: strings.reactions.sentence(name, joinGifts(ordered.map(gift))),
			at
		});
	}
	return sentences.sort((a, b) => b.at.localeCompare(a.at));
}

/** "a heart ❤️", "a heart ❤️ and a hug 🫂", "a heart ❤️, a hug 🫂 and a smile 😊". */
function joinGifts(gifts: string[]): string {
	if (gifts.length === 1) return gifts[0];
	return strings.reactions.joinLast(gifts.slice(0, -1).join(', '), gifts[gifts.length - 1]);
}
