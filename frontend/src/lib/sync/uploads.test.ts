import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { Attachment } from '#lib/api/attachments.ts';
import { ApiError } from '#lib/api/client.ts';
import type { EvertoldDb } from '#lib/sync/db.ts';
import { enqueue } from '#lib/sync/outbox.ts';
import { rememberAuth } from '#lib/sync/session.ts';
import { freshDb, makeAttachment } from '#lib/sync/test-helpers.ts';
import {
	drainUploads,
	extensionFor,
	pendingForEntry,
	pendingUploadCount,
	queuePhoto,
	queueRecording,
	releaseStuck
} from '#lib/sync/uploads.ts';

type Upload = NonNullable<Parameters<typeof drainUploads>[1]>;

function blob(): Blob {
	return new Blob([new Uint8Array([1, 2, 3])], { type: 'audio/webm' });
}

function okUpload(): ReturnType<typeof vi.fn<Upload>> {
	return vi.fn<Upload>(async () => makeAttachment() as Attachment);
}

describe('uploads', () => {
	let db: EvertoldDb;

	beforeEach(async () => {
		db = freshDb();
		await rememberAuth(db, {
			status: 'active',
			person_id: 'person-1',
			journal_id: null,
			is_steward: false,
			display_name: null,
			has_grants: false,
			default_surface: null
		} as never);
	});

	afterEach(async () => {
		await db.delete();
	});

	async function queue(entryId = 'entry-1', at = new Date('2026-12-09T10:00:00Z')) {
		return queueRecording(db, {
			entryId,
			blob: blob(),
			mime: 'audio/webm',
			durationMs: 1000,
			now: at
		});
	}

	it('queueRecording stores blob before any network call', async () => {
		const upload = okUpload();
		const row = await queue();

		const stored = await db.pendingUploads.get(row.id);
		expect(upload).not.toHaveBeenCalled();
		expect(stored?.state).toBe('queued');
		expect(stored?.person_id).toBe('person-1');
		// fake-indexeddb may clone the Blob as a plain object; size/type are what survive.
		expect(stored?.blob.size).toBe(3);
		expect(stored?.filename).toMatch(/^recording-\d{4}-\d{2}-\d{2}\.webm$/);
	});

	it('queueRecording refuses an empty blob', async () => {
		await expect(
			queueRecording(db, { entryId: 'e', blob: new Blob([]), mime: 'audio/webm', durationMs: 0 })
		).rejects.toThrow();
		expect(await db.pendingUploads.count()).toBe(0);
	});

	it('queuePhoto names a jpg and stores dimensions', async () => {
		const row = await queuePhoto(db, {
			entryId: 'entry-1',
			blob: new Blob(['x'], { type: 'image/jpeg' }),
			width: 4,
			height: 3,
			now: new Date('2026-12-09T10:00:00Z')
		});
		const stored = await db.pendingUploads.get(row.id);
		expect(stored?.filename).toMatch(/^photo-\d{4}-\d{2}-\d{2}\.jpg$/);
		expect(stored?.duration_ms).toBeNull();
		expect(stored?.width).toBe(4);
		expect(stored?.height).toBe(3);
		expect(stored?.state).toBe('queued');
	});

	it('queuePhoto refuses an empty blob', async () => {
		await expect(
			queuePhoto(db, { entryId: 'e', blob: new Blob([]), width: 1, height: 1 })
		).rejects.toThrow();
		expect(await db.pendingUploads.count()).toBe(0);
	});

	it('drainUploads forwards dimensions', async () => {
		const upload = okUpload();
		await queuePhoto(db, {
			entryId: 'entry-1',
			blob: new Blob(['x'], { type: 'image/jpeg' }),
			width: 4,
			height: 3
		});

		await drainUploads(db, upload);

		expect(upload.mock.calls[0][1]).toMatchObject({ width: 4, height: 3, durationMs: null });
		expect(await db.pendingUploads.count()).toBe(0);
	});

	it('drainUploads deletes the row on success', async () => {
		const upload = okUpload();
		const row = await queue();

		expect(await drainUploads(db, upload)).toEqual({ uploaded: 1 });

		expect(await db.pendingUploads.count()).toBe(0);
		expect(upload.mock.calls[0][1].attachmentId).toBe(row.id);
	});

	it('drainUploads uploads a queued row while features.voiceRecording is false', async () => {
		// drainUploads never consults the feature store; a recording already on the device
		// uploads even after the Steward turns voice recording off.
		const upload = okUpload();
		await queue();
		expect((await drainUploads(db, upload)).uploaded).toBe(1);
	});

	it("drainUploads waits for the entry's create op", async () => {
		const upload = okUpload();
		const row = await queue('entry-1');
		await enqueue(db, { entity_id: 'entry-1', action: 'create', payload: { body: 'x' } });

		expect(await drainUploads(db, upload)).toEqual({ uploaded: 0 });

		expect(upload).not.toHaveBeenCalled();
		const stored = await db.pendingUploads.get(row.id);
		expect(stored?.state).toBe('queued');
		expect(stored?.attempts).toBe(0);
	});

	it('drainUploads marks 413 stuck and keeps the blob, continues', async () => {
		const first = await queue('entry-1', new Date('2026-12-09T10:00:00Z'));
		const second = await queue('entry-2', new Date('2026-12-09T10:01:00Z'));
		const upload = vi
			.fn<Upload>()
			.mockRejectedValueOnce(new ApiError(413, 'too big'))
			.mockResolvedValueOnce(makeAttachment());

		expect(await drainUploads(db, upload)).toEqual({ uploaded: 1 });

		const stuck = await db.pendingUploads.get(first.id);
		expect(stuck?.state).toBe('stuck');
		expect(stuck?.last_status).toBe(413);
		expect(stuck?.blob.size).toBe(3);
		expect(await db.pendingUploads.get(second.id)).toBeUndefined();
		expect(await pendingUploadCount(db)).toBe(0);
	});

	it('drainUploads rethrows offline and keeps the row', async () => {
		const row = await queue();
		const upload = vi.fn<Upload>().mockRejectedValue(new ApiError(0, 'offline'));

		await expect(drainUploads(db, upload)).rejects.toBeInstanceOf(ApiError);

		const stored = await db.pendingUploads.get(row.id);
		expect(stored?.state).toBe('queued');
		expect(stored?.attempts).toBe(1);
		expect(stored?.last_status).toBe(0);
	});

	it('drainUploads rethrows a non-ApiError and leaves the row untouched', async () => {
		const row = await queue();
		const upload = vi.fn<Upload>().mockRejectedValue(new TypeError('bug'));

		await expect(drainUploads(db, upload)).rejects.toBeInstanceOf(TypeError);

		expect((await db.pendingUploads.get(row.id))?.attempts).toBe(0);
	});

	it("drainUploads ignores another person's rows", async () => {
		const upload = okUpload();
		const row = await queue();
		await db.pendingUploads.update(row.id, { person_id: 'person-2' });

		expect(await drainUploads(db, upload)).toEqual({ uploaded: 0 });

		expect(upload).not.toHaveBeenCalled();
		expect((await db.pendingUploads.get(row.id))?.state).toBe('queued');
		expect(await pendingUploadCount(db)).toBe(0);
		expect(await pendingForEntry(db, 'entry-1')).toEqual([]);
	});

	it('retry after a lost 201 is harmless', async () => {
		const row = await queue();
		const upload = okUpload();
		// Simulate the crash between the 201 and the delete: restore the row after the first drain.
		await drainUploads(db, upload);
		await db.pendingUploads.put(row);

		await drainUploads(db, upload);

		expect(upload).toHaveBeenCalledTimes(2);
		expect(upload.mock.calls[1][1].attachmentId).toBe(upload.mock.calls[0][1].attachmentId);
		expect(await db.pendingUploads.count()).toBe(0);
	});

	it('releaseStuck deletes only a stuck row', async () => {
		const row = await queue();
		await expect(releaseStuck(db, row.id)).rejects.toThrow();
		expect(await db.pendingUploads.count()).toBe(1);

		await db.pendingUploads.update(row.id, { state: 'stuck' });
		await releaseStuck(db, row.id);
		expect(await db.pendingUploads.count()).toBe(0);
	});

	it('extensionFor strips mime parameters and falls back to webm', () => {
		expect(extensionFor('audio/webm;codecs=opus')).toBe('webm');
		expect(extensionFor('audio/mp4')).toBe('m4a');
		expect(extensionFor('Audio/OGG')).toBe('ogg');
		expect(extensionFor('audio/x-wav')).toBe('wav');
		expect(extensionFor('audio/mpeg')).toBe('mp3');
		expect(extensionFor('')).toBe('webm');
	});
});
