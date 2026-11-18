import type { AdminAudience, AdminPerson } from '#lib/api/admin.ts';
import { strings } from '#lib/strings.ts';

/**
 * Pure logic for the groups screen. As with `admin/people.ts`, these functions choose
 * which copy applies; they never author it.
 */

/**
 * People eligible for a journal's audiences: everyone holding a grant on it, minus the
 * Journaler themselves — they always see their own journal, so putting them in a group is
 * meaningless and confusing.
 */
export function eligibleMembers(people: AdminPerson[], journalId: string): AdminPerson[] {
	return people.filter(
		(person) => person.journal_id === journalId && person.role !== 'journaler' && !person.is_steward
	);
}

export function defaultAudienceLabel(audience: AdminAudience): string {
	return audience.is_default ? strings.audiences.defaultIsSet : '';
}

/**
 * Warns when a journal has no standing default: every standing entry is then visible to
 * nobody but the Journaler. A journal with no groups at all is the worst case, not an
 * exempt one.
 */
export function missingDefaultWarning(audiences: AdminAudience[]): string | null {
	return audiences.some((audience) => audience.is_default)
		? null
		: strings.audiences.defaultMissingWarning;
}

export function memberSummary(audience: AdminAudience, people: AdminPerson[]): string {
	const byId = new Map(people.map((person) => [person.id, person.display_name]));
	// An id with no matching person is skipped rather than rendered as a blank: a membership
	// row can in principle outlive a person, and the screen must not crash on it.
	const names = audience.member_ids
		.map((id) => byId.get(id))
		.filter((name): name is string => name !== undefined);

	if (names.length === 0) return strings.audiences.noMembers;
	if (names.length === 1) return strings.audiences.memberJust(names[0]);
	if (names.length === 2) return strings.audiences.memberPair(names[0], names[1]);
	return strings.audiences.memberMany(names[0], names[1], names.length - 2);
}
