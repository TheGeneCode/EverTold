import type { MirrorEntry } from '#lib/sync/db.ts';

/**
 * Which unfinished story `/write` should pick up, or none.
 *
 * Pure, and separate from the screen for the same reason `entryDisplay.ts` is: "what counts as
 * a story worth resuming" is a rule with edges (an emptied draft, a story answering a
 * different question, two drafts written the same second) and those edges deserve a unit test
 * that does not need a mounted component to reach them.
 *
 * The caller passes rows from `listEntries`, which has already dropped trashed rows and
 * unresolved conflict copies. This function only narrows further; it never widens.
 */

/** A draft with words in it. */
function hasWords(entry: MirrorEntry): boolean {
	return entry.body.trim() !== '' || (entry.title ?? '').trim() !== '';
}

/**
 * Most recently *worked on* first — `updated_at`, not `created_at`.
 *
 * Deliberately not `mirror.ts`'s `newestFirst`: that one orders by `created_at` because it has
 * an online twin whose SQL says `created_at desc`. There is no server list here, and a story
 * started last week and edited this morning is the one somebody means by "what I was writing".
 * Ties fall back to `created_at` and then to a descending id (UUIDv7, so descending id is
 * newest-minted), which makes the order total and the tests deterministic.
 */
function lastWorkedOnFirst(a: MirrorEntry, b: MirrorEntry): number {
	if (a.updated_at !== b.updated_at) return b.updated_at.localeCompare(a.updated_at);
	if (a.created_at !== b.created_at) return b.created_at.localeCompare(a.created_at);
	return b.id.localeCompare(a.id);
}

/**
 * The story `/write` resumes, or `null` for a blank page.
 *
 * `answeredPromptId` is the `?prompt=` on the URL. When it is set the writer came here to
 * answer one specific question, so only a draft already linked to that question may be
 * resumed — otherwise tapping a question would drop somebody into an unrelated half-story,
 * and tapping the same question twice would fork two answers to it.
 */
export function pickResumableDraft(
	entries: MirrorEntry[],
	answeredPromptId: string | null = null
): MirrorEntry | null {
	const candidates = entries
		.filter((entry) => entry.status === 'draft' && hasWords(entry))
		.sort(lastWorkedOnFirst);
	const newest = candidates[0] ?? null;
	if (newest === null) return null;
	if (answeredPromptId !== null && newest.answered_prompt_id !== answeredPromptId) return null;
	return newest;
}
