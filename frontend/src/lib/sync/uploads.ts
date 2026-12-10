import { uploadAttachment } from '#lib/api/attachments.ts';
import { ApiError } from '#lib/api/client.ts';
import type { EvertoldDb, PendingUpload } from '#lib/sync/db.ts';
import { uuidv7 } from '#lib/sync/ids.ts';
import { isPending } from '#lib/sync/outbox.ts';
import { readAuth } from '#lib/sync/session.ts';

/**
 * Server answers that no retry can change: the entry is gone or not this person's (404), the
 * id is already taken by a different upload (409), the file is too large (413), the bytes are
 * not a file the server accepts (415), or the form itself is refused (422). The 409 also covers
 * the per-entry file cap (`TooManyAttachmentsError`). Retrying any
 * of these would fail the same way forever and keep the engine spinning, so the row is marked
 * `stuck` instead. Everything else — offline (0), 401, 429, 5xx — is transient.
 */
export const PERMANENT_STATUSES: ReadonlySet<number> = new Set([404, 409, 413, 415, 422]);

/**
 * The filename extension for a recorder or photo mime. `MediaRecorder` reports parameters
 * (`audio/webm;codecs=opus`), so only the bare type is matched. Cosmetic only: the server
 * sniffs the bytes and decides the stored type itself, so an unrecognised mime falls back to
 * `webm`, the Chrome/Firefox recorder default, rather than refusing a recording.
 */
export function extensionFor(mime: string): 'webm' | 'm4a' | 'ogg' | 'wav' | 'mp3' | 'jpg' {
	const bare = mime.split(';')[0].trim().toLowerCase();
	switch (bare) {
		case 'image/jpeg':
			return 'jpg';
		case 'audio/mp4':
		case 'audio/x-m4a':
		case 'audio/aac':
			return 'm4a';
		case 'audio/ogg':
			return 'ogg';
		case 'audio/wav':
		case 'audio/wave':
		case 'audio/x-wav':
			return 'wav';
		case 'audio/mpeg':
		case 'audio/mp3':
			return 'mp3';
		default:
			return 'webm';
	}
}

/** `YYYY-MM-DD` in the device's own calendar — the day the person remembers recording it. */
function localDate(now: Date): string {
	const month = String(now.getMonth() + 1).padStart(2, '0');
	const day = String(now.getDate()).padStart(2, '0');
	return `${now.getFullYear()}-${month}-${day}`;
}

/**
 * Write a recording to IndexedDB before anything touches the network. From the moment this
 * resolves the recording survives airplane mode, a dropped connection, and a closed tab; only
 * a confirmed upload (`drainUploads`) or the person's own choice (`releaseStuck`) removes it.
 */
export async function queueRecording(
	db: EvertoldDb,
	input: { entryId: string; blob: Blob; mime: string; durationMs: number; now?: Date }
): Promise<PendingUpload> {
	// Rule: an empty blob is refused, never queued. A zero-byte row could only ever end as a
	// server refusal and a `stuck` row holding nothing; the UI turns this Error into kind copy
	// ("That recording didn't catch any sound") while the person is still there to try again.
	if (input.blob.size === 0) {
		throw new Error('The recording is empty.');
	}
	const now = input.now ?? new Date();
	return enqueueUpload(
		db,
		{
			entry_id: input.entryId,
			blob: input.blob,
			mime: input.mime,
			filename: `recording-${localDate(now)}.${extensionFor(input.mime)}`,
			duration_ms: input.durationMs,
			width: null,
			height: null
		},
		now
	);
}

/**
 * Queue a prepared photo (`photos/prepare.ts` output: always JPEG). Same durability promise as
 * `queueRecording`: from the moment this resolves the photo survives a closed tab.
 */
export async function queuePhoto(
	db: EvertoldDb,
	input: { entryId: string; blob: Blob; width: number; height: number; now?: Date }
): Promise<PendingUpload> {
	// Rule: an empty blob is refused, never queued (same reasoning as `queueRecording`).
	if (input.blob.size === 0) {
		throw new Error('The photo is empty.');
	}
	const now = input.now ?? new Date();
	const mime = input.blob.type || 'image/jpeg';
	return enqueueUpload(
		db,
		{
			entry_id: input.entryId,
			blob: input.blob,
			mime,
			filename: `photo-${localDate(now)}.${extensionFor(mime)}`,
			duration_ms: null,
			width: input.width,
			height: input.height
		},
		now
	);
}

/** The one write both `queueRecording` and `queuePhoto` end in. */
async function enqueueUpload(
	db: EvertoldDb,
	fields: Pick<
		PendingUpload,
		'entry_id' | 'blob' | 'mime' | 'filename' | 'duration_ms' | 'width' | 'height'
	>,
	now: Date
): Promise<PendingUpload> {
	// Rule: `readAuth` runs inside a transaction that also covers `meta`, the same reasoning as
	// `outbox.ts::enqueue` — a concurrent `adoptIdentity` either fully precedes or fully follows
	// this write, so the row is never stamped for a person who has already signed out.
	return db.transaction('rw', db.pendingUploads, db.meta, async () => {
		const auth = await readAuth(db);
		const row: PendingUpload = {
			// Rule: the id is client-minted and is the server's idempotency key. It is fixed
			// here, once, so every retry — including one after a lost 201 — names the same upload.
			id: uuidv7(),
			...fields,
			person_id: auth?.person_id ?? null,
			created_at: now.toISOString(),
			state: 'queued',
			attempts: 0,
			last_status: null
		};
		// Rule: a single `put` — the row lands whole or not at all.
		await db.pendingUploads.put(row);
		return row;
	});
}

/**
 * The fresh copy of `id` if it is still ready to send right now, else `null`.
 *
 * Re-read per row rather than trusted from the snapshot `drainUploads` started with, because
 * the snapshot can go stale while an earlier row's upload is on the wire: another tab may have
 * uploaded and deleted this row, or a device handoff may have changed who is signed in. All
 * three reads share one transaction so the person check and the outbox check see one state.
 */
async function readyToSend(
	db: EvertoldDb,
	id: string,
	personId: string | null
): Promise<PendingUpload | null> {
	return db.transaction('r', db.pendingUploads, db.meta, db.outbox, async () => {
		const row = await db.pendingUploads.get(id);
		if (row === undefined || row.state !== 'queued') return null;
		// Rule: another person's row is never touched (device handoff — same rule as
		// `outbox.ts::claim`). Sending it under this session would earn a 404 and mark a
		// recording that is perfectly uploadable by its owner `stuck`.
		const auth = await readAuth(db);
		const current = auth?.person_id ?? null;
		if (current !== personId || row.person_id !== current) return null;
		// Rule: wait while the outbox still holds any op for this entry — its create may not have
		// reached the server, and uploading now would earn a 404 and a wrongly `stuck` row. No
		// attempt is counted: nothing was tried. `drainOutbox` runs first in the same cycle, so a
		// skip here means that op failed transiently and the engine will retry the whole cycle.
		if (await isPending(db, row.entry_id)) return null;
		return row;
	});
}

/**
 * Send the current person's queued recordings, oldest first. Runs inside the engine's
 * single-flight cycle, after `drainOutbox` and before `drainPull`.
 *
 * A row is deleted ONLY after the server has confirmed it. Every other outcome keeps the blob.
 */
export async function drainUploads(
	db: EvertoldDb,
	upload: typeof uploadAttachment = uploadAttachment
): Promise<{ uploaded: number }> {
	const auth = await readAuth(db);
	const personId = auth?.person_id ?? null;
	// Rule: only `queued` rows of the current person, ordered by `created_at`. `stuck` rows wait
	// for the person to decide; they are never retried automatically.
	const queued = await db.pendingUploads
		.where('state')
		.equals('queued')
		.filter((row) => row.person_id === personId)
		.sortBy('created_at');

	let uploaded = 0;
	// Rule: one at a time, never in parallel — a 10 MB recording must not compete with another
	// for a phone's connection, and a transient failure stops the drain at the first row it hits.
	for (const { id } of queued) {
		const row = await readyToSend(db, id, personId);
		if (row === null) continue;

		try {
			await upload(row.entry_id, {
				attachmentId: row.id,
				blob: row.blob,
				filename: row.filename,
				durationMs: row.duration_ms,
				width: row.width ?? null,
				height: row.height ?? null
			});
		} catch (error) {
			// Rule: a non-`ApiError` (a bug, not a server answer) rethrows unchanged and touches
			// nothing — the row stays exactly as it was.
			if (!(error instanceof ApiError)) throw error;
			if (PERMANENT_STATUSES.has(error.status)) {
				// Rule: a permanent refusal marks the row `stuck` and KEEPS the blob — never
				// delete. Only the person can let it go (phase 5's "Save a copy to this device"
				// then `releaseStuck`). One bad recording must not block the rest, so continue.
				await db.pendingUploads.update(row.id, {
					state: 'stuck',
					last_status: error.status,
					attempts: row.attempts + 1
				});
				continue;
			}
			// Rule: any other `ApiError` (0 offline, 401, 429, 5xx) is transient: count the
			// attempt, record what was seen, keep the row queued, and rethrow so the engine backs
			// off exactly as it does for a failed outbox push.
			await db.pendingUploads.update(row.id, {
				last_status: error.status,
				attempts: row.attempts + 1
			});
			throw error;
		}

		// Rule: success (201, a new row or the server's idempotent repeat) is the only path that
		// deletes. A crash between the 201 and this delete is harmless: the next drain re-sends
		// the same id and the server answers with the row it already has.
		await db.pendingUploads.delete(row.id);
		uploaded += 1;
	}
	return { uploaded };
}

/** The current person's recordings for one entry that the server has not confirmed (queued
 * and stuck alike), oldest first — what the entry screen shows as "still on this device". */
export async function pendingForEntry(db: EvertoldDb, entryId: string): Promise<PendingUpload[]> {
	const auth = await readAuth(db);
	const personId = auth?.person_id ?? null;
	return db.pendingUploads
		.where('entry_id')
		.equals(entryId)
		.filter((row) => row.person_id === personId)
		.sortBy('created_at');
}

/**
 * How many of the current person's recordings are still `queued` — what the engine's follow-up
 * cycle and the status chip read. `stuck` rows are excluded: no cycle can move them, so
 * counting them would spin the engine forever. Another person's rows are excluded for the same
 * reason — `drainUploads` never sends them under this session.
 */
export async function pendingUploadCount(db: EvertoldDb): Promise<number> {
	const auth = await readAuth(db);
	const personId = auth?.person_id ?? null;
	return db.pendingUploads
		.where('state')
		.equals('queued')
		.filter((row) => row.person_id === personId)
		.count();
}

/**
 * Let go of a `stuck` recording once the person has saved a copy elsewhere. The only delete
 * besides a confirmed upload.
 *
 * Refuses anything but the current person's `stuck` row: a `queued` row may still upload, and
 * deleting it here would lose a recording the server never received. A row already gone (another
 * tab released it) is a no-op.
 */
export async function releaseStuck(db: EvertoldDb, id: string): Promise<void> {
	await db.transaction('rw', db.pendingUploads, db.meta, async () => {
		const row = await db.pendingUploads.get(id);
		if (row === undefined) return;
		if (row.state !== 'stuck') {
			throw new Error('Only a recording that cannot be sent may be released.');
		}
		const auth = await readAuth(db);
		if (row.person_id !== (auth?.person_id ?? null)) {
			throw new Error("Another person's recording cannot be released from this session.");
		}
		await db.pendingUploads.delete(id);
	});
}
