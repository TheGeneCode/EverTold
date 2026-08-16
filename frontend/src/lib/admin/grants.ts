import type { AdminPerson, PersonGrant } from '$lib/api/admin';

/**
 * Pure presentation logic for the grant section, split out for the same reason
 * `lib/admin/people.ts` is: these functions choose which journal or which line of copy
 * applies, they never author it and they never fetch.
 */

/** One journal a Steward could hand somebody, named by its writer. */
export interface GrantableJournal {
	journal_id: string;
	journaler_display_name: string;
}

/**
 * Which journals are still on offer for this person.
 *
 * Three exclusions, and each one is a real bug if it is missed:
 *
 * * **Their own journal.** The server refuses it with a 409 (`SelfGrantError`), so offering
 *   it would be a control that exists only to fail.
 * * **Journals they already read.** `grant_viewer` is idempotent, so re-granting is harmless
 *   — but an option that does nothing is one an elder's helper has to think about (§19).
 * * **People with no journal.** `AdminPerson.journal_id` is also set for a *viewer* (it is
 *   the journal they were invited to read), so filtering on `journal_id` alone would offer
 *   another Viewer's invitation as if it were a journal to hand out.
 */
export function grantableJournals(
	people: AdminPerson[],
	person: AdminPerson | null,
	grants: PersonGrant[]
): GrantableJournal[] {
	const held = new Set(grants.map((grant) => grant.journal_id));
	return people
		.filter(
			(candidate) =>
				candidate.role === 'journaler' &&
				candidate.journal_id !== null &&
				candidate.id !== person?.id &&
				!held.has(candidate.journal_id)
		)
		.map((candidate) => ({
			journal_id: candidate.journal_id as string,
			journaler_display_name: candidate.display_name
		}))
		.sort((a, b) => a.journaler_display_name.localeCompare(b.journaler_display_name));
}
