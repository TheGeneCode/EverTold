import type { MirrorPrompt } from '#lib/sync/db.ts';

/**
 * How many questions from the family are still waiting for this writer.
 *
 * Derived from the mirror rather than from `/notifications`, deliberately. Three reasons:
 * the notification list is online-only by design (a cached bell would be a cached permission
 * decision), a derived count needs no read-state and so can never get stuck, and the pile is
 * already on the device with `author_person_id` on every row — the tab must be honest with no
 * signal, because the kitchen-table iPad is where it is read.
 *
 * "From the family" means somebody *else* asked. A question the writer composed for themselves
 * is not news to them, which is the same guard `notifications/service.py::record_question`
 * applies server-side; the two must agree or the badge and the email would tell different
 * stories about the same pile.
 *
 * Reservoir questions (`author_person_id === null`) are excluded for the same reason: nobody
 * asked, the app offered, and there is no person waiting on an answer.
 *
 * Fan-out children (`parent_prompt_id` set) are excluded to match `record_question` — one
 * deliberate Steward action should not read as six people waiting.
 */
export function waitingQuestionCount(prompts: MirrorPrompt[], ownPersonId: string | null): number {
	return prompts.filter(
		(prompt) =>
			prompt.is_deleted === 0 &&
			prompt.author_person_id !== null &&
			prompt.author_person_id !== ownPersonId &&
			prompt.parent_prompt_id === null &&
			// `snoozed` counts: the elder pushed it back, they did not deal with it. `answered`,
			// `skipped` and `template` do not — which is what makes the badge clear itself with
			// nothing to mark read.
			(prompt.state === 'pile' || prompt.state === 'snoozed' || prompt.state === 'offered')
	).length;
}
