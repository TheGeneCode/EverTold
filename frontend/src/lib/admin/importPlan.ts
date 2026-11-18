import type { ImportDecision, ImportPerson, ImportPlan } from '#lib/api/imports.ts';
import { strings } from '#lib/strings.ts';

/**
 * Pure display logic for the import screen. As with `admin/audiences.ts`, these functions
 * choose which copy applies; they never author it.
 */

/** "3 new memories, 1 already here, 1 needs your decision." — never a table of raw counts. */
export function planSummary(plan: ImportPlan): string {
	const { new: added, updated, identical, conflict } = plan.totals;

	if (added === 0 && updated === 0 && conflict === 0) {
		return strings.importArchive.summaryAllIdentical;
	}

	const parts: string[] = [];
	if (added > 0) parts.push(strings.importArchive.summaryNew(added));
	if (updated > 0) parts.push(strings.importArchive.summaryUpdated(updated));
	if (identical > 0) parts.push(strings.importArchive.summaryAlreadyHere(identical));
	if (conflict > 0) parts.push(strings.importArchive.summaryNeedsDecision(conflict));

	return `${parts.join(', ')}.`;
}

/** True when applying would change nothing at all. The button says "Nothing to import". */
export function isNoOp(plan: ImportPlan): boolean {
	return plan.totals.new === 0 && plan.totals.updated === 0 && plan.totals.conflict === 0;
}

/** The Steward's starting answers: the server's suggestions, grants left unticked. */
export function defaultDecisions(people: ImportPerson[]): ImportDecision[] {
	return people.map((person) =>
		person.suggested_action === 'map'
			? {
					archive_person_id: person.archive_person_id,
					action: 'map',
					local_person_id: person.local_person_id,
					restore_grant: person.suggested_restore_grant
				}
			: {
					archive_person_id: person.archive_person_id,
					action: 'create',
					local_person_id: null,
					restore_grant: false
				}
	);
}

/**
 * Local people a `map` decision may target — exactly the set `resolve_id_map`
 * (`backend/src/evertold/importer/people.py`) will accept, drawn from every candidate's own
 * suggested match rather than a separate directory call. Their label is the archive person's
 * own name, which for a `by_id` or `by_name` match is the local person's real name too.
 */
export function localPeopleOptions(people: ImportPerson[]): { id: string; label: string }[] {
	const seen = new Map<string, string>();
	for (const person of people) {
		if (person.local_person_id !== null && !seen.has(person.local_person_id)) {
			seen.set(person.local_person_id, person.display_name);
		}
	}
	return [...seen.entries()].map(([id, label]) => ({ id, label }));
}

/** Plain-language reason a person row shows: "Already here", "Someone here has this name", … */
export function matchLabel(person: ImportPerson): string {
	switch (person.match) {
		case 'by_id':
			return strings.importArchive.matchById;
		case 'by_name':
			return strings.importArchive.matchByName;
		case 'ambiguous':
			return strings.importArchive.matchAmbiguous;
		case 'none':
			return strings.importArchive.matchNone;
	}
}

/**
 * Blocks the Import button with a reason, or null when the decisions are coherent.
 *
 * Mirrors `resolve_id_map` (`backend/src/evertold/importer/people.py`) so the Steward is told
 * before the request, not by a 400 after it: the journaler cannot be skipped, a `map` needs a
 * `local_person_id` this plan actually surfaced, and no two archive people may land on the
 * same local person.
 */
export function decisionProblem(
	people: ImportPerson[],
	decisions: ImportDecision[]
): string | null {
	const knownLocalIds = new Set(
		people.map((person) => person.local_person_id).filter((id): id is string => id !== null)
	);
	const journaler = people.find((person) => person.is_journaler) ?? null;
	const claimedLocalIds = new Set<string>();

	for (const decision of decisions) {
		if (decision.action === 'skip') {
			if (journaler !== null && decision.archive_person_id === journaler.archive_person_id) {
				return strings.importArchive.problemJournalerSkipped(journaler.display_name);
			}
			continue;
		}

		let localId: string;
		if (decision.action === 'map') {
			if (decision.local_person_id === null || !knownLocalIds.has(decision.local_person_id)) {
				return strings.importArchive.problemMapNeedsTarget;
			}
			localId = decision.local_person_id;
		} else {
			localId = decision.archive_person_id;
		}

		if (claimedLocalIds.has(localId)) {
			return strings.importArchive.problemDuplicateMap;
		}
		claimedLocalIds.add(localId);
	}

	return null;
}
