/**
 * Mirror operations for a change in *which journals* this person may read.
 *
 * Why this exists: `revoke_viewer` removes the journal from the server's
 * `_reachable_journal_ids`, so the server's tombstone sweep can never again name rows from that
 * journal -- doing so would leak ids from a journal the person no longer has any relationship
 * with (see `backend/src/evertold/sync/reach.py`). Every pull therefore carries `journal_ids`,
 * and the client forgets rows from journals that left it.
 *
 * Rows with a pending outbox op survive the prune (CLAUDE.md: a local unsynced draft must never
 * be silently lost). Their push will be refused by the server with the usual kind copy.
 */
import {
	AUTH_KEY,
	CURSOR_KEY,
	type EvertoldDb,
	REACHABLE_JOURNALS_KEY,
	RESYNC_SEEN_KEY
} from '#lib/sync/db.ts';
import { pendingEntityIds } from '#lib/sync/outbox.ts';

/**
 * Move the cursor back to 0. The only sanctioned way to move the cursor *backwards*:
 * `applyPull` refuses a page behind the stored cursor, so a server-requested restart has to
 * clear it first.
 */
export async function resetCursor(db: EvertoldDb): Promise<void> {
	await db.meta.put({ key: CURSOR_KEY, value: 0 });
}

/** The last `resync_rev` the server reported, echoed as `resync_seen` on every pull. */
export async function readResyncSeen(db: EvertoldDb): Promise<number> {
	const row = await db.meta.get(RESYNC_SEEN_KEY);
	return typeof row?.value === 'number' ? row.value : 0;
}

/**
 * Remember the server's `resync_rev`. Without the echo, every page of a restart-from-0 sweep
 * would end below the marker and the server would ask for a resync again forever.
 *
 * `monotonic` (normal pages) never lowers the stored value, so an older page resolving late
 * cannot re-arm a resync the client already honoured. The `resync: true` page stores its marker
 * as-is: it is the server's authoritative statement of the current value.
 */
export async function recordResyncSeen(
	db: EvertoldDb,
	rev: number,
	{ monotonic }: { monotonic: boolean }
): Promise<void> {
	if (monotonic && rev <= (await readResyncSeen(db))) return;
	await db.meta.put({ key: RESYNC_SEEN_KEY, value: rev });
}

function sameIds(stored: unknown, wanted: readonly string[]): boolean {
	return (
		Array.isArray(stored) &&
		stored.length === wanted.length &&
		stored.every((id, i) => id === wanted[i])
	);
}

function cachedPersonId(value: unknown): string | null {
	if (typeof value !== 'object' || value === null || !('person_id' in value)) return null;
	const personId = (value as { person_id: unknown }).person_id;
	return typeof personId === 'string' ? personId : null;
}

async function withoutPending(db: EvertoldDb, ids: string[]): Promise<string[]> {
	const pending = await pendingEntityIds(db, ids);
	return ids.filter((id) => !pending.has(id));
}

/**
 * Forget mirror rows from every journal not in `journalIds`, except rows with a pending outbox
 * op and this person's own asks (the server keeps sending those via the author arm).
 *
 * Must be called inside a transaction that includes entries, prompts, reactions, outbox and
 * meta -- it does not open its own, so the prune commits together with the page it rode on.
 * Does no work when `journalIds` equals the set stored last time, so the usual pull costs one
 * meta read. Facts are untouched: they are Journaler-only, and a Journaler's own journal is
 * always reachable.
 */
export async function pruneUnreachable(
	db: EvertoldDb,
	journalIds: readonly string[]
): Promise<void> {
	const wanted = [...new Set(journalIds)].sort();
	const stored = await db.meta.get(REACHABLE_JOURNALS_KEY);
	if (sameIds(stored?.value, wanted)) return;

	// The explicit empty branch matters: a `noneOf([])` regression would silently prune nothing.
	const entryCandidates = (
		wanted.length === 0
			? await db.entries.toCollection().primaryKeys()
			: await db.entries.where('journal_id').noneOf(wanted).primaryKeys()
	) as string[];
	const entryIds = await withoutPending(db, entryCandidates);
	await db.entries.bulkDelete(entryIds);

	if (entryIds.length > 0) {
		const reactionCandidates = (await db.reactions
			.where('entry_id')
			.anyOf(entryIds)
			.primaryKeys()) as string[];
		await db.reactions.bulkDelete(await withoutPending(db, reactionCandidates));
	}

	// Without a cached identity the client cannot tell its own asks apart, so prompts stay.
	const me = cachedPersonId((await db.meta.get(AUTH_KEY))?.value);
	if (me !== null) {
		const unreachablePrompts =
			wanted.length === 0
				? db.prompts.toCollection()
				: db.prompts.where('journal_id').noneOf(wanted);
		const promptCandidates = (await unreachablePrompts
			.filter((prompt) => prompt.author_person_id !== me)
			.primaryKeys()) as string[];
		await db.prompts.bulkDelete(await withoutPending(db, promptCandidates));
	}

	await db.meta.put({ key: REACHABLE_JOURNALS_KEY, value: wanted });
}
