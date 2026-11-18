import { db } from '#lib/sync/db.ts';
import { isPending } from '#lib/sync/outbox.ts';

export type ChipState = 'hidden' | 'pending' | 'local' | 'shared';

/**
 * What the chip says about one entry.
 *
 * There is deliberately no "failed" state for a network problem. Offline is a status, never
 * an error dialog (UX-PRINCIPLES §13) — the text is durably in the outbox, so the honest
 * message is "not shared yet", not "we couldn't save that".
 */
export async function chipFor(entryId: string | null, typing: boolean): Promise<ChipState> {
	if (typing) return 'pending';
	if (entryId === null) return 'hidden';
	return (await isPending(db, entryId)) ? 'local' : 'shared';
}
