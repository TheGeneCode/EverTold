import { db, type MirrorReaction } from '#lib/sync/db.ts';
import { engine } from '#lib/sync/engine.ts';
import { uuidv7 } from '#lib/sync/ids.ts';
import {
	entryReactions,
	listAllMirrorReactions,
	putReaction,
	reactionFor
} from '#lib/sync/mirror.ts';
import { enqueue, localWrite } from '#lib/sync/outbox.ts';

/**
 * Every reaction read and write goes through here — the reaction sibling of `entries.ts` and
 * `prompts.ts`. Reads are mirror-only; the one write applies optimistically then queues a
 * single `set` op carrying the *desired state*.
 *
 * One verb, not two, and one stable row id per (entry, person, emoji) triple. Together those
 * make `enqueue`'s coalescing correct: a tap-untap-tap collapses into one op whose payload is
 * the last intent, instead of a queue of alternating ops whose relative order would decide the
 * outcome.
 */
export function listEntryReactions(entryId: string): Promise<MirrorReaction[]> {
	return entryReactions(db, entryId);
}

export function listAllReactions(): Promise<MirrorReaction[]> {
	return listAllMirrorReactions(db);
}

/** The live emoji this person has left on one memory — what the bar renders as pressed. */
export async function myEmoji(entryId: string, personId: string): Promise<string[]> {
	const rows = await entryReactions(db, entryId);
	return rows.filter((row) => row.person_id === personId).map((row) => row.emoji);
}

/**
 * Leave this emoji, or take it back if it is already there. Returns the row's new state.
 *
 * The id is reused across toggles — minted once, then found again through the compound index —
 * because the server's UNIQUE index makes re-reacting a *restore* of that same row, and because
 * a stable id is what the outbox coalesces on.
 *
 * `person_display_name` and `label` are left null on the optimistic row: this device cannot
 * name an arbitrary emoji and should not guess at the reactor's own display name. The push ack
 * fills both in, and the only screen that renders them (the Journaler's) is not this device.
 */
export async function toggleReaction(
	entryId: string,
	personId: string,
	emoji: string
): Promise<MirrorReaction> {
	const nowIso = new Date().toISOString();
	const updated = await localWrite(db, db.reactions, async () => {
		const existing = await reactionFor(db, entryId, personId, emoji);
		const on = existing === undefined || existing.is_deleted === 1;

		const next: MirrorReaction =
			existing === undefined
				? {
						id: uuidv7(),
						entry_id: entryId,
						person_id: personId,
						person_display_name: null,
						emoji,
						label: null,
						rev: 0,
						created_at: nowIso,
						updated_at: nowIso,
						deleted_at: null,
						is_deleted: 0
					}
				: {
						...existing,
						updated_at: nowIso,
						deleted_at: on ? null : nowIso,
						is_deleted: on ? 0 : 1
					};

		await putReaction(db, next);
		await enqueue(db, {
			entity: 'reaction',
			entity_id: next.id,
			action: 'set',
			payload: { entry_id: entryId, emoji, on }
		});
		return next;
	});
	void engine.syncNow();
	return updated;
}
