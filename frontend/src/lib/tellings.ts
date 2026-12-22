import type { Entry } from '#lib/api/entries.ts';
import { entryHeading } from '#lib/journaler/entryDisplay.ts';
import type { MirrorEntry, MirrorJournal } from '#lib/sync/db.ts';
import { readableJournals } from '#lib/viewer/selection.ts';

/**
 * Pure rules for shared questions: one question sent to several Journalers links their answers
 * through `telling_group_id`. Both reading pages share these, so the filters live in one place.
 */

export interface Telling {
	entryId: string;
	journalerName: string;
	/** The reader wrote this one themselves. */
	own: boolean;
	heading: string;
}

/** A journal a question could also be sent to. */
export interface AskCandidate {
	journalId: string;
	name: string;
}

function byName(a: string, b: string): number {
	return a < b ? -1 : a > b ? 1 : 0;
}

/**
 * The other tellings of `entry` a reader should see, sorted by journalerName.
 *
 * A candidate in a journal the reader's mirror does not know is skipped: with no name to show,
 * "someone" would be worse than nothing.
 */
export function otherTellings(
	entry: Pick<Entry, 'id' | 'telling_group_id'>,
	candidates: readonly MirrorEntry[],
	journals: readonly MirrorJournal[],
	personId: string
): Telling[] {
	const groupId = entry.telling_group_id;
	if (groupId === null || groupId === undefined) return [];
	const byId = new Map(journals.map((journal) => [journal.id, journal]));
	return candidates
		.flatMap((candidate): Telling[] => {
			const journal = byId.get(candidate.journal_id);
			if (
				journal === undefined ||
				candidate.id === entry.id ||
				candidate.telling_group_id !== groupId ||
				candidate.status !== 'published' ||
				candidate.is_deleted !== 0 ||
				candidate.is_conflict !== 0
			) {
				return [];
			}
			return [
				{
					entryId: candidate.id,
					journalerName: journal.journaler_display_name,
					own: journal.journaler_person_id === personId,
					heading: entryHeading(candidate)
				}
			];
		})
		.sort((a, b) => byName(a.journalerName, b.journalerName) || byName(a.entryId, b.entryId));
}

/** Other journals this person may also send a question to, from the Viewer's mirror. */
export function alsoAskCandidates(
	journals: readonly MirrorJournal[],
	selectedJournalId: string | null,
	personId: string
): AskCandidate[] {
	return readableJournals(journals, personId)
		.filter((journal) => journal.id !== selectedJournalId)
		.map((journal) => ({ journalId: journal.id, name: journal.journaler_display_name }))
		.sort((a, b) => byName(a.name, b.name));
}
