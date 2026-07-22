import type { Entry } from '$lib/api/entries';
import { CURSOR_KEY, type EvertoldDb, type MirrorEntry, toMirrorEntry } from '$lib/sync/db';

export interface PullResponse {
	entries: Entry[];
	tombstones: { id: string; rev: number }[];
	new_cursor: number;
	has_more: boolean;
}

export async function readCursor(db: EvertoldDb): Promise<number> {
	const row = await db.meta.get(CURSOR_KEY);
	return typeof row?.value === 'number' ? row.value : 0;
}

/**
 * Apply one pull page: upsert rows, drop tombstoned ids, advance the cursor — all in one
 * transaction.
 *
 * Atomicity is the whole point. If the cursor advanced and the rows did not, the next pull
 * would ask for `rev > new_cursor` and those entries would never be sent again — a silently
 * missing memory, which is the failure this project cares about most.
 *
 * A tombstone means "forget this id": the row was trashed, or it is no longer visible to
 * this person. Both need the same local action, so they arrive as one list.
 *
 * A page whose `new_cursor` is *behind* what is already stored is dropped whole. That can
 * only mean this page is stale -- most likely two overlapping pull requests resolving out of
 * order -- and applying it anyway would let its tombstones delete a row a newer, already-
 * applied page just confirmed as live. A page whose cursor merely repeats the stored one
 * (an exact retry) is still applied: bulkPut/bulkDelete are idempotent, so replaying it is
 * harmless.
 */
export async function applyPull(db: EvertoldDb, page: PullResponse): Promise<void> {
	await db.transaction('rw', db.entries, db.meta, async () => {
		if (page.new_cursor < (await readCursor(db))) return;
		if (page.entries.length > 0) {
			await db.entries.bulkPut(page.entries.map(toMirrorEntry));
		}
		if (page.tombstones.length > 0) {
			await db.entries.bulkDelete(page.tombstones.map((stone) => stone.id));
		}
		await db.meta.put({ key: CURSOR_KEY, value: page.new_cursor });
	});
}

/**
 * Upsert a single row the server just confirmed (a push ack). Does not touch the cursor:
 * the pull that carries this rev is what may advance it.
 */
export async function putEntry(db: EvertoldDb, entry: Entry): Promise<void> {
	await db.entries.put(toMirrorEntry(entry));
}

/** My Journal's list: live entries, newest-written first, conflict copies excluded. */
export async function listMirrorEntries(
	db: EvertoldDb,
	journalId: string,
	options: { trashed?: boolean } = {}
): Promise<MirrorEntry[]> {
	const wanted = options.trashed === true ? 1 : 0;
	const rows = await db.entries.where('journal_id').equals(journalId).toArray();
	return rows
		.filter((row) => row.is_deleted === wanted && row.is_conflict === 0)
		.sort((a, b) =>
			a.created_at === b.created_at
				? b.id.localeCompare(a.id)
				: b.created_at.localeCompare(a.created_at)
		);
}

export function getMirrorEntry(db: EvertoldDb, entryId: string): Promise<MirrorEntry | undefined> {
	return db.entries.get(entryId);
}

/** Conflict copies awaiting a decision, newest first. Phase 5 renders these. */
export async function listConflicts(db: EvertoldDb, journalId: string): Promise<MirrorEntry[]> {
	const rows = await db.entries.where('journal_id').equals(journalId).toArray();
	return rows
		.filter((row) => row.is_conflict === 1 && row.is_deleted === 0)
		.sort((a, b) => b.created_at.localeCompare(a.created_at));
}

/**
 * Throw the mirror away and forget the cursor, so the next sync re-pulls from 0.
 *
 * The outbox is deliberately left alone: it holds writes the server has never seen, and
 * wiping it would lose exactly the unsynced draft CLAUDE.md forbids losing.
 */
export async function wipeMirror(db: EvertoldDb): Promise<void> {
	await db.transaction('rw', db.entries, db.meta, async () => {
		await db.entries.clear();
		await db.meta.delete(CURSOR_KEY);
	});
}
