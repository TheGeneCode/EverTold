import { isRemoved } from '#lib/admin/removal.ts';
import { writtenJournalId } from '#lib/admin/people.ts';
import type { AdminPerson, PersonGrant } from '#lib/api/admin.ts';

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
 * * **People with no journal of their own.** `writtenJournalId`, not `role === 'journaler'` —
 *   a Steward who also writes has a `role` of "steward" and their journal was silently
 *   vanishing from every other person's picker.
 * * **People who are no longer in the family.** A removed person's journal is retired: it has
 *   left every Viewer's app, so offering it as something to grant would put a reader on a journal
 *   they cannot see.
 */
export function grantableJournals(
	people: AdminPerson[],
	person: AdminPerson | null,
	grants: PersonGrant[]
): GrantableJournal[] {
	const held = new Set(grants.map((grant) => grant.journal_id));
	return people
		.map((candidate) => ({
			candidate,
			// The journal they *write*, never one they were invited to read. Reading
			// `candidate.journal_id` was the bug: it is also set for a viewer (it is their
			// invitation), and it is the *primary* journal, so a Steward who also writes —
			// whose primary role is "steward" — had their journal silently vanish from every
			// other person's picker.
			written: writtenJournalId(candidate)
		}))
		.filter(
			({ candidate, written }) =>
				written !== null &&
				candidate.id !== person?.id &&
				!held.has(written) &&
				!isRemoved(candidate)
		)
		.map(({ candidate, written }) => ({
			journal_id: written as string,
			journaler_display_name: candidate.display_name
		}))
		.sort((a, b) => a.journaler_display_name.localeCompare(b.journaler_display_name));
}
