import type { Ask } from '#lib/api/asks.ts';
import type { MirrorJournal, MirrorPrompt } from '#lib/sync/db.ts';
import { strings } from '#lib/strings.ts';

export type AskStatus =
	| { readonly kind: 'waiting' }
	| { readonly kind: 'answered'; readonly entryId: string }
	/** Answered, but this device has not been told whether the answer is readable. */
	| { readonly kind: 'answered-unresolved' };

/** One question in "Questions you have asked", ready to render. */
export interface AskListItem {
	readonly prompt: MirrorPrompt;
	readonly status: AskStatus;
	readonly journalerName: string;
}

/**
 * What became of one question, from the asker's side.
 *
 * The mirror knows the *prompt's* state; only the server knows whether the answering entry is
 * one this person may read. So an `answered` prompt with no resolved answer renders as
 * "answered" with no link, never as a promise of something to open. Three consequences fall
 * out of that, and all three are wanted:
 *
 * * offline, every answered question reads as `answered-unresolved` — honest, not broken;
 * * an answer written privately stays `answered-unresolved` forever, and the asker is never
 *   told that an entry exists;
 * * a grant revoked after the fact silently drops it back to `answered-unresolved` on the
 *   next online read.
 */
export function askStatus(prompt: MirrorPrompt, resolved: Ask | undefined): AskStatus {
	if (resolved?.answer_entry_id != null) {
		return { kind: 'answered', entryId: resolved.answer_entry_id };
	}
	const answered = prompt.state === 'answered' || resolved?.state === 'answered';
	return answered ? { kind: 'answered-unresolved' } : { kind: 'waiting' };
}

/** The line under a question in "Questions you've asked". Never mentions an unreadable answer. */
export function askStatusLabel(status: AskStatus, journalerName: string): string {
	return status.kind === 'waiting'
		? strings.viewer.askWaiting
		: strings.viewer.askAnswered(journalerName);
}

/**
 * Whether the asker may still reword or remove this question. The client twin of the server's
 * `prompts/authoring.py::is_locked`: only a waiting question can change. Reads the merged
 * status, not `prompt.state`, so an answer the server has resolved locks the row even before
 * this device's mirror has pulled it.
 */
export function canChangeAsk(item: AskListItem): boolean {
	return item.status.kind === 'waiting';
}

/**
 * Merge the mirror's questions with the server's answer resolution.
 *
 * Mirror-first: a question composed offline and not yet pushed has no server row at all, and
 * must still appear in the list the moment it is typed (CLAUDE.md — a local unsynced draft
 * must never be silently lost).
 *
 * `journals` is the cached journal list rather than a lookup derived from `resolved`, because
 * an offline device has no `resolved` rows at all and still has to name whose question this
 * was. A journal missing from both leaves the name empty, which `askStatusLabel` only ever
 * reaches on an answered row — and an unnamed "answered" line is still true.
 */
export function mergeAsks(
	prompts: readonly MirrorPrompt[],
	resolved: readonly Ask[],
	journals: readonly MirrorJournal[] = []
): AskListItem[] {
	const byId = new Map(resolved.map((ask) => [ask.id, ask]));
	const names = new Map<string, string>(
		journals.map((journal) => [journal.id, journal.journaler_display_name])
	);
	for (const ask of resolved) names.set(ask.journal_id, ask.journaler_display_name);

	return prompts.map((prompt) => ({
		prompt,
		status: askStatus(prompt, byId.get(prompt.id)),
		journalerName: names.get(prompt.journal_id) ?? ''
	}));
}
