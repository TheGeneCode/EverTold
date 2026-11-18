import type { MirrorReaction } from '#lib/sync/db.ts';
import { strings } from '#lib/strings.ts';

/**
 * Turning reactions into sentences any reader can read — the one place any reader's view of a
 * reaction is worded, Journaler and Viewer alike.
 *
 * The rule this module exists to enforce: **nobody is ever shown a bare emoji.** An 80-year-old
 * handed "❤️❤️🚲 · 3" has been given a puzzle, not evidence that their family read them. So a
 * reaction reaches them as "Jill sent a heart ❤️ and a hug 🫂" — a name, an English word, and the
 * emoji as decoration beside it. That is now the reason for both audiences: the Viewer list is
 * also what tells a reader what they themselves sent. The Viewer who chose the emoji still gets
 * the compact bar; this side is where the words matter.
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
	/** True for the reader's own line. Pinned first, and worded "You sent …". */
	isYou: boolean;
}

export interface SentenceOptions {
	/**
	 * The person reading the list, when there is one. Their own line is worded in the second
	 * person and pinned to the top.
	 *
	 * Pinning, rather than letting their line fall wherever recency puts it, is what makes this
	 * list double as the reaction bar's feedback: "what did I just send?" has to be answerable at
	 * a fixed place on the screen, not found by reading five relatives' lines first. Home passes
	 * nothing — a Journaler never reacts to their own memory (`reactions/service.py` refuses it),
	 * so there is no line of theirs to pin.
	 */
	youPersonId?: string | null;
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
export function reactionSentences(
	rows: MirrorReaction[],
	options: SentenceOptions = {}
): ReactionSentence[] {
	const youPersonId = options.youPersonId;
	const byPerson = new Map<string, MirrorReaction[]>();
	for (const row of rows) {
		const bucket = byPerson.get(row.person_id);
		if (bucket === undefined) byPerson.set(row.person_id, [row]);
		else bucket.push(row);
	}

	const sentences: ReactionSentence[] = [];
	for (const [personId, group] of byPerson) {
		const ordered = [...group].sort((a, b) => a.created_at.localeCompare(b.created_at));
		// Guarded explicitly against a nullish `youPersonId` so a row whose `person_id` is
		// somehow absent can never match "nobody is reading" and get worded as "You".
		const isYou = youPersonId != null && personId === youPersonId;
		// A reactor whose display name has not arrived yet (an optimistic row from this very
		// device, or a pull that has not caught up) is named by the copy layer rather than left
		// blank — "Someone sent a heart" is still true and still warm. The second person wins
		// over a display name that has synced: "You sent a heart" is what the reader needs, and
		// "Elaine sent a heart" under Elaine's own tap is not wrong, just useless.
		const name = isYou
			? strings.reactions.you
			: (ordered[0].person_display_name ?? strings.reactions.someone);
		const at = ordered.reduce(
			(latest, row) => (row.created_at > latest ? row.created_at : latest),
			ordered[0].created_at
		);
		sentences.push({
			personId,
			text: strings.reactions.sentence(name, joinGifts(ordered.map(gift))),
			at,
			isYou
		});
	}
	return sentences.sort((a, b) => {
		if (a.isYou !== b.isYou) return a.isYou ? -1 : 1;
		return b.at.localeCompare(a.at);
	});
}

/** "a heart ❤️", "a heart ❤️ and a hug 🫂", "a heart ❤️, a hug 🫂 and a smile 😊". */
function joinGifts(gifts: string[]): string {
	if (gifts.length === 1) return gifts[0];
	return strings.reactions.joinLast(gifts.slice(0, -1).join(', '), gifts[gifts.length - 1]);
}
