import type { AdminPerson } from '#lib/api/admin.ts';
import type { Prompt } from '#lib/api/prompts.ts';
import { strings } from '#lib/strings.ts';
import type { AskCandidate } from '#lib/tellings.ts';

/**
 * Pure grouping and reordering logic for the Steward's pile screen, in the same shape as
 * `admin/audiences.ts`: these functions decide *what* the screen shows and which writes a tap
 * implies; the component does the fetching.
 */

export interface PromptGroup {
	state: Prompt['state'];
	heading: string;
	prompts: Prompt[];
}

/** One position write the screen should PATCH. */
export interface PositionWrite {
	id: string;
	position: number;
}

/**
 * Reading order for the Steward: what is being asked right now, then what is queued, then the
 * history. Answered before skipped because "what have they written" is the thing a Steward
 * actually comes here to check.
 */
const GROUP_ORDER: { state: Prompt['state']; heading: string }[] = [
	{ state: 'offered', heading: strings.adminPrompts.offeredHeading },
	{ state: 'pile', heading: strings.adminPrompts.pileHeading },
	{ state: 'snoozed', heading: strings.adminPrompts.snoozedHeading },
	{ state: 'answered', heading: strings.adminPrompts.answeredHeading },
	{ state: 'skipped', heading: strings.adminPrompts.skippedHeading }
];

/** The screen's sections, empty ones dropped — an empty "Passed over" heading says nothing. */
export function groupByState(prompts: Prompt[]): PromptGroup[] {
	return GROUP_ORDER.map((group) => ({
		...group,
		prompts: prompts.filter((prompt) => prompt.state === group.state)
	})).filter((group) => group.prompts.length > 0);
}

/** Where a question came from, in the Steward's vocabulary rather than the elder's. */
export function sourceLabel(prompt: Prompt): string {
	return prompt.source === 'reservoir'
		? strings.adminPrompts.sourceReservoir
		: strings.adminPrompts.sourceCustom;
}

/**
 * The rows the up/down controls act on: custom questions still waiting, in pile order.
 *
 * Reservoir questions are excluded because the server refuses to reorder them (409 from
 * `reorder_custom`) — the reservoir's own rotation decides which one comes next.
 */
export function reorderable(prompts: Prompt[]): Prompt[] {
	return prompts
		.filter((prompt) => prompt.source === 'custom' && prompt.state === 'pile')
		.sort((a, b) =>
			a.position === b.position ? a.created_at.localeCompare(b.created_at) : a.position - b.position
		);
}

/**
 * The position writes that move one custom question up (-1) or down (+1) by one place.
 *
 * Renumbers the reorderable pile to 0..n-1 around the move and emits only the rows whose
 * position actually changes — usually two. Renumbering rather than swapping two positions is
 * what makes this correct when the pile has gaps (`compose_custom` uses max+1, so a retired
 * question leaves one) or duplicates (two questions composed offline on two devices): a bare
 * swap of equal positions would silently do nothing, which reads as a broken button.
 *
 * Returns `[]` at either end of the list, or for a prompt that is not reorderable at all.
 */
export function movePrompt(pile: Prompt[], promptId: string, direction: -1 | 1): PositionWrite[] {
	const ordered = reorderable(pile);
	const index = ordered.findIndex((prompt) => prompt.id === promptId);
	const target = index + direction;
	if (index === -1 || target < 0 || target >= ordered.length) return [];

	const moved = [...ordered];
	moved.splice(target, 0, ...moved.splice(index, 1));
	return moved
		.map((prompt, position) => ({ id: prompt.id, position, from: prompt.position }))
		.filter((write) => write.from !== write.position)
		.map(({ id, position }) => ({ id, position }));
}

/**
 * Other journals the Steward may send this question to as well: every live journal somebody
 * writes, except the one being composed in. De-duplicated by journal, sorted by name.
 */
export function stewardAlsoAskCandidates(
	people: readonly AdminPerson[],
	currentJournalId: string
): AskCandidate[] {
	const found = new Map<string, AskCandidate>();
	for (const person of people) {
		for (const journal of person.journals) {
			if (journal.relation !== 'writes' || journal.retired) continue;
			if (journal.journal_id === currentJournalId || found.has(journal.journal_id)) continue;
			found.set(journal.journal_id, {
				journalId: journal.journal_id,
				name: journal.journaler_display_name
			});
		}
	}
	return [...found.values()].sort((a, b) => (a.name < b.name ? -1 : a.name > b.name ? 1 : 0));
}
