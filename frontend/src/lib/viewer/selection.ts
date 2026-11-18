import { safeStorage } from '#lib/journaler/storage.ts';
import type { MirrorJournal } from '#lib/sync/db.ts';

/**
 * Which journal the Viewer's Journal tab is currently pointed at.
 *
 * Remembered on the device rather than server-side, and for the same reason the text size is:
 * §10 says a control must not change between visits, and a tab labelled "Mary's Journal"
 * yesterday must still say that today. Whose journal somebody reads most is a property of the
 * person, not of the account, so nothing about it is worth a round trip.
 */
const STORAGE_KEY = 'evertold.viewer.journal';

/** The journals this person reads rather than writes — the only ones the shell offers. */
export function readableJournals(
	journals: readonly MirrorJournal[],
	viewerPersonId: string
): MirrorJournal[] {
	return journals.filter((journal) => journal.journaler_person_id !== viewerPersonId);
}

/**
 * The journal to show, given what was remembered. A remembered id that is no longer reachable
 * — a revoked grant, a Steward's tidy-up — falls back to the first journal rather than to
 * nothing: a Viewer who can still read somebody must never find an empty tab.
 */
export function pickSelectedJournal(
	journals: readonly MirrorJournal[],
	rememberedId: string | null
): MirrorJournal | null {
	if (journals.length === 0) return null;
	return journals.find((journal) => journal.id === rememberedId) ?? journals[0];
}

export function readSelectedJournalId(): string | null {
	try {
		return safeStorage()?.getItem(STORAGE_KEY) ?? null;
	} catch {
		return null;
	}
}

export function writeSelectedJournalId(journalId: string): void {
	try {
		safeStorage()?.setItem(STORAGE_KEY, journalId);
	} catch {
		// A choice that cannot be remembered still holds for this visit.
	}
}
