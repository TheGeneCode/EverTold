import type { AdminPerson, RemovalImpact } from '#lib/api/admin.ts';
import { strings } from '#lib/strings.ts';

/**
 * Pure presentation logic for taking somebody out of the family, split out for the same reason
 * `lib/admin/grants.ts` is: these functions choose which sentence applies, they never author it
 * and they never fetch.
 */

export function isRemoved(person: AdminPerson): boolean {
	return person.removed_at !== null;
}

export function livePeople(people: AdminPerson[]): AdminPerson[] {
	return people.filter((person) => !isRemoved(person));
}

export function removedPeople(people: AdminPerson[]): AdminPerson[] {
	return people.filter(isRemoved);
}

/**
 * Why removal is refused, in words, or null when it is allowed.
 *
 * Read from `impact.blocked`, which the server computes with the same helper `remove_person`
 * raises on — so the sentence on screen and the 409 the button would have produced cannot
 * disagree.
 */
export function removalBlockedReason(impact: RemovalImpact | null): string | null {
	if (impact === null) return null;
	if (impact.blocked === 'self') return strings.admin.removeBlockedSelf;
	if (impact.blocked === 'last_steward') return strings.admin.removeBlockedLastSteward;
	return null;
}

/**
 * Whether removal is blocked for a reason that can never change from this screen.
 *
 * `self` is permanent — the Steward viewing their own page cannot stop being themselves, unlike
 * `last_steward`, which a second Steward could lift. Showing the disclosure for a block that can
 * never lift teaches nothing; the whole "take out of the family" section should not render at all.
 */
export function removalPermanentlyBlocked(impact: RemovalImpact | null): boolean {
	return impact !== null && impact.blocked === 'self';
}

/**
 * Every consequence that applies, heaviest first.
 *
 * The journal comes first and always: the user's requirement for this screen is that removing
 * somebody who *writes* is warned about heavily, in plain sentences, before the control. A
 * Viewer-only removal produces the short list, which is correct — there is nothing heavy about
 * it, and padding it would teach the Steward to skim the one that matters.
 */
export function removalWarnings(impact: RemovalImpact | null): string[] {
	if (impact === null) return [];
	const name = impact.display_name;
	const warnings: string[] = [];
	if (impact.writes_journal_id !== null) {
		warnings.push(strings.admin.removeWritesJournal(name, impact.writes_journal_title ?? ''));
		warnings.push(
			impact.entry_count === 0
				? strings.admin.removeWritesNoEntries(name)
				: strings.admin.removeWritesEntries(impact.entry_count, name)
		);
		if (impact.reader_count > 0) {
			warnings.push(strings.admin.removeWritesReaders(impact.reader_count));
		}
	}
	if (impact.reads_count > 0) warnings.push(strings.admin.removeReads(impact.reads_count));
	if (impact.device_count > 0) warnings.push(strings.admin.removeDevices(impact.device_count));
	return warnings;
}

/**
 * Whether to offer the "save a copy first" link, and for which journal.
 *
 * Only when there is something to lose: a journal with no memories in it is the mistaken-addition
 * case this whole feature exists for, and offering an export of an empty archive is a step that
 * only teaches the Steward that this screen's advice can be ignored.
 */
export function exportFirstJournalId(impact: RemovalImpact | null): string | null {
	if (impact === null || impact.writes_journal_id === null || impact.entry_count === 0) {
		return null;
	}
	return impact.writes_journal_id;
}
