import { type EvertoldDb } from '#lib/sync/db.ts';

/**
 * How much of the family's writing this device has already shown its owner.
 *
 * One number, not a set of ids: `rev` is a single monotonic server counter (ARCHITECTURE
 * §Sync), so "everything at or below this rev has been seen" answers the whole question. Per
 * device by design — read state is local, and it means a shared iPad does not mark Grandad's
 * entries read because his wife looked at them on her phone.
 *
 * Stored in `meta`, which `wipeMirror` deliberately leaves alone: a re-pull rebuilds the
 * entries, and re-announcing three months of family writing as "new" would be worse than
 * useless.
 */
export const SEEN_REV_KEY = 'viewer_seen_rev';

export async function readSeenRev(db: EvertoldDb): Promise<number> {
	const row = await db.meta.get(SEEN_REV_KEY);
	return typeof row?.value === 'number' ? row.value : 0;
}

/**
 * Raise the watermark. Never lowers it: two tabs settling in either order, or a stale page
 * finishing after a fresh one, must not resurrect entries as "new".
 */
export async function markSeen(db: EvertoldDb, rev: number): Promise<void> {
	const current = await readSeenRev(db);
	if (rev > current) await db.meta.put({ key: SEEN_REV_KEY, value: rev });
}
