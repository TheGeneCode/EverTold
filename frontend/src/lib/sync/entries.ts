import type { Entry, EntryDraft, Visibility } from '#lib/api/entries.ts';
import { db, type MirrorEntry } from '#lib/sync/db.ts';
import { engine } from '#lib/sync/engine.ts';
import { uuidv7 } from '#lib/sync/ids.ts';
import {
	type EntryFilter,
	getMirrorEntry,
	listAllMirrorEntries,
	listMirrorEntries,
	type MirrorWindow,
	newMirrorEntries,
	putEntry,
	windowAllMirrorEntries,
	windowMirrorEntries
} from '#lib/sync/mirror.ts';
import { enqueue, localWrite } from '#lib/sync/outbox.ts';

/**
 * Every journaler read and write goes through here.
 *
 * Reads are mirror-only — not "mirror, then network on miss". A miss means the entry is not
 * in this device's mirror, and a network call would fail offline anyway; the sync engine is
 * what refills the mirror, on its own schedule. That is what makes offline the same code path
 * rather than a degraded mode.
 *
 * Writes apply optimistically to the mirror and queue an op. The screen updates instantly,
 * and the outbox is what eventually reconciles with the server.
 */
export function listEntries(
	journalId: string,
	options: { trashed?: boolean } = {}
): Promise<MirrorEntry[]> {
	return listMirrorEntries(db, journalId, options);
}

/**
 * Every live entry this device has pulled, across every journal — what the Viewer's family
 * feed renders from. Mirror-only for the same reason as `listEntries`.
 */
export function listAllEntries(): Promise<MirrorEntry[]> {
	return listAllMirrorEntries(db);
}

/** One screenful of `listEntries` — what My Journal and a Viewer's journal render. */
export function windowEntries(
	journalId: string,
	options: { trashed?: boolean; limit: number }
): Promise<MirrorWindow<MirrorEntry>> {
	return windowMirrorEntries(db, journalId, options);
}

/** One screenful of `listAllEntries`, narrowed by `include` — what the family feed renders. */
export function windowAllEntries(options: {
	limit: number;
	include?: EntryFilter;
}): Promise<MirrorWindow<MirrorEntry>> {
	return windowAllMirrorEntries(db, options);
}

/** Everything `include` accepts stamped after `sinceRev` — the feed's unread set. */
export function newEntries(sinceRev: number, include?: EntryFilter): Promise<MirrorEntry[]> {
	return newMirrorEntries(db, sinceRev, include);
}

export function getEntry(entryId: string): Promise<MirrorEntry | undefined> {
	return getMirrorEntry(db, entryId);
}

/**
 * Mint an entry locally. The id is final from this moment — no remapping after sync.
 *
 * `predicted`: share targets the server will derive for this draft (a narrowed private-question
 * answer, per `journaler/answerAudience.ts`). Mirror-only: never sent, because the server
 * derives the real audience on create.
 */
export async function createEntry(
	journalId: string,
	draft: EntryDraft,
	predicted: { audience_ids?: string[]; person_ids?: string[] } = {}
): Promise<Entry> {
	const nowIso = new Date().toISOString();
	const entry: Entry = {
		id: uuidv7(),
		journal_id: journalId,
		title: draft.title ?? null,
		body: draft.body ?? '',
		status: 'draft',
		visibility: draft.visibility ?? 'standing',
		occurred_precision: draft.occurred_precision ?? 'unknown',
		occurred_start: draft.occurred_start ?? null,
		occurred_end: draft.occurred_end ?? null,
		era_label: draft.era_label ?? null,
		answered_prompt_id: draft.answered_prompt_id ?? null,
		// A locally-minted entry answers no prompt row the client can resolve; the server
		// fills this in on the next pull. Never surfaced on the Journaler's own writing view.
		answered_prompt_text: null,
		conflict_of_entry_id: null,
		// A locally-minted draft has no attachments yet — uploads only happen against a
		// server-known entry id.
		attachments: [],
		audience_ids: [...(predicted.audience_ids ?? [])],
		person_ids: [...(predicted.person_ids ?? [])],
		created_at: nowIso,
		updated_at: nowIso,
		deleted_at: null,
		// rev 0 means "the server has never stamped this" — the same convention SyncMixin
		// uses. It is deliberately NOT sent as a base_rev.
		rev: 0
	};
	await localWrite(db, db.entries, async () => {
		await putEntry(db, entry);
		await enqueue(db, {
			entity_id: entry.id,
			action: 'create',
			payload: { journal_id: journalId, ...draft }
		});
	});
	void engine.syncNow();
	return entry;
}

export async function patchEntry(entryId: string, patch: EntryDraft): Promise<Entry> {
	const updated = await localWrite(db, db.entries, async () => {
		const current = await getMirrorEntry(db, entryId);
		if (current === undefined) throw new Error(`Entry ${entryId} is not in the mirror`);

		const next: Entry = { ...current, ...patch, updated_at: new Date().toISOString() };
		await putEntry(db, next);
		await enqueue(db, {
			entity_id: entryId,
			action: 'update',
			payload: { ...patch },
			// The rev this edit was based on. `enqueue` keeps the FIRST one it sees across
			// coalesced updates, which is what makes the server's conflict check meaningful.
			// rev 0 (never stamped) sends null: there is no server version to race.
			base_rev: current.rev === 0 ? null : current.rev
		});
		return next;
	});
	void engine.syncNow();
	return updated;
}

async function simpleOp(
	entryId: string,
	action: 'publish' | 'trash' | 'restore',
	patch: Partial<Entry>
): Promise<Entry> {
	const updated = await localWrite(db, db.entries, async () => {
		const current = await getMirrorEntry(db, entryId);
		if (current === undefined) throw new Error(`Entry ${entryId} is not in the mirror`);
		const next: Entry = { ...current, ...patch };
		await putEntry(db, next);
		await enqueue(db, { entity_id: entryId, action, payload: {} });
		return next;
	});
	void engine.syncNow();
	return updated;
}

export function publishEntry(entryId: string): Promise<Entry> {
	return simpleOp(entryId, 'publish', { status: 'published' });
}

export function trashEntry(entryId: string): Promise<Entry> {
	return simpleOp(entryId, 'trash', { deleted_at: new Date().toISOString() });
}

export function restoreEntry(entryId: string): Promise<Entry> {
	return simpleOp(entryId, 'restore', { deleted_at: null });
}

export async function setVisibility(
	entryId: string,
	visibility: Visibility,
	targets: { audience_ids?: string[]; person_ids?: string[] } = {}
): Promise<Entry> {
	const updated = await localWrite(db, db.entries, async () => {
		const current = await getMirrorEntry(db, entryId);
		if (current === undefined) throw new Error(`Entry ${entryId} is not in the mirror`);
		// Mirror the targets being queued, so the picker reopens on what the writer just chose
		// even offline. Non-custom visibility clears them, exactly as `set_visibility` deletes
		// the share rows.
		const isCustom = visibility === 'custom';
		const next: Entry = {
			...current,
			visibility,
			audience_ids: isCustom ? [...(targets.audience_ids ?? [])] : [],
			person_ids: isCustom ? [...(targets.person_ids ?? [])] : []
		};
		await putEntry(db, next);
		await enqueue(db, {
			entity_id: entryId,
			action: 'set_visibility',
			payload: {
				visibility,
				audience_ids: targets.audience_ids ?? [],
				person_ids: targets.person_ids ?? []
			}
		});
		return next;
	});
	void engine.syncNow();
	return updated;
}
