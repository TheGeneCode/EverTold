import { listJournals } from '#lib/api/journals.ts';
import { db, type MirrorJournal } from '#lib/sync/db.ts';
import { getMirrorJournal, listMirrorJournals, putJournals } from '#lib/sync/mirror.ts';

/**
 * Journal reads for the app shell.
 *
 * Journals carry no `rev` and never travel through `pull`, so unlike entries and prompts they
 * have no sync engine keeping them fresh. The shape here is cache-first with a background
 * refresh: every screen renders instantly from the mirror — which is what lets an offline boot
 * still name whose journal the tab points at — and the refresh corrects it when there is a
 * connection.
 */

export function cachedJournals(): Promise<MirrorJournal[]> {
	return listMirrorJournals(db);
}

export function cachedJournal(journalId: string): Promise<MirrorJournal | undefined> {
	return getMirrorJournal(db, journalId);
}

/**
 * Ask the server what this person can reach and re-cache the answer.
 *
 * Falls back to the cache on any failure rather than propagating: a Viewer opening the app in
 * a dead spot must see their family's journals, not an error. The caller therefore always gets
 * a usable list, and can tell the two apart by `fresh`.
 */
export async function refreshJournals(): Promise<{ journals: MirrorJournal[]; fresh: boolean }> {
	try {
		const journals = await listJournals();
		await putJournals(db, journals);
		return { journals, fresh: true };
	} catch {
		return { journals: await cachedJournals(), fresh: false };
	}
}
