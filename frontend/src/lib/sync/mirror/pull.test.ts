import { describe, expect, it } from 'vitest';
import type { Entry } from '#lib/api/entries.ts';
import type { Prompt } from '#lib/api/prompts.ts';
import type { EvertoldDb } from '#lib/sync/db.ts';
import { applyPull, readCursor } from '#lib/sync/mirror.ts';
import { makeAttachment, makeEntry, makePrompt } from '#lib/sync/test-helpers.ts';
import { page, withFreshDb } from './helpers';

/**
 * The mirror is disposable, but only as long as the cursor never runs ahead of the rows it
 * claims to cover: a gap there means the server stops resending entries the device never
 * stored, and a memory disappears with no error anywhere. Hence the atomicity test.
 */

let db: EvertoldDb;
withFreshDb((fresh) => (db = fresh));

describe('applyPull', () => {
	it('upserts entries and advances the cursor', async () => {
		await applyPull(
			db,
			page({
				entries: [makeEntry({ id: 'a' }), makeEntry({ id: 'b' })],
				new_cursor: 7
			})
		);

		expect(await db.entries.count()).toBe(2);
		expect(await readCursor(db)).toBe(7);
	});

	it('deletes tombstoned ids', async () => {
		await applyPull(
			db,
			page({ entries: [makeEntry({ id: 'a' }), makeEntry({ id: 'b' })], new_cursor: 4 })
		);

		await applyPull(db, page({ entry_tombstones: [{ id: 'a', rev: 5 }], new_cursor: 5 }));

		expect(await db.entries.get('a')).toBeUndefined();
		expect(await db.entries.get('b')).toBeDefined();
		expect(await readCursor(db)).toBe(5);
	});

	it('is atomic on failure', async () => {
		await applyPull(db, page({ entries: [makeEntry({ id: 'a' })], new_cursor: 3 }));

		// A row with no primary key: IndexedDB refuses it, so the whole page must roll back.
		const malformed = { ...makeEntry({ id: 'b' }), id: undefined } as unknown as Entry;
		await expect(applyPull(db, page({ entries: [malformed], new_cursor: 9 }))).rejects.toThrow();

		expect(await readCursor(db)).toBe(3);
		expect(await db.entries.count()).toBe(1);
	});

	it('is additive across a second pull from the new cursor', async () => {
		await applyPull(db, page({ entries: [makeEntry({ id: 'a' })], new_cursor: 3 }));
		await applyPull(db, page({ entries: [makeEntry({ id: 'b' })], new_cursor: 9 }));

		expect(await db.entries.get('a')).toBeDefined();
		expect(await db.entries.get('b')).toBeDefined();
		expect(await readCursor(db)).toBe(9);
	});

	it('applying an empty page still advances the cursor', async () => {
		await applyPull(db, page({ new_cursor: 5 }));

		expect(await readCursor(db)).toBe(5);
		expect(await db.entries.count()).toBe(0);
	});

	it('applies a page containing only tombstones', async () => {
		await applyPull(db, page({ entries: [makeEntry({ id: 'a' })], new_cursor: 1 }));
		await applyPull(db, page({ entry_tombstones: [{ id: 'a', rev: 2 }], new_cursor: 2 }));

		expect(await db.entries.count()).toBe(0);
		expect(await readCursor(db)).toBe(2);
	});

	it('tolerates a tombstone naming an id never seen locally', async () => {
		await expect(
			applyPull(db, page({ entry_tombstones: [{ id: 'never-pulled', rev: 1 }], new_cursor: 1 }))
		).resolves.toBeUndefined();

		expect(await readCursor(db)).toBe(1);
	});

	it('drops an entry that is tombstoned in the same page (the tombstone wins)', async () => {
		await applyPull(
			db,
			page({
				entries: [makeEntry({ id: 'a' })],
				entry_tombstones: [{ id: 'a', rev: 2 }],
				new_cursor: 1
			})
		);

		expect(await db.entries.get('a')).toBeUndefined();
	});

	it('ignores a page whose cursor would move the mirror backward', async () => {
		await applyPull(db, page({ entries: [makeEntry({ id: 'a' })], new_cursor: 9 }));
		// As if a slower, stale pull response landed after a newer one already advanced the
		// mirror: applying it would let its tombstone erase a row the newer page confirmed
		// as live.
		await applyPull(db, page({ entry_tombstones: [{ id: 'a', rev: 1 }], new_cursor: 3 }));

		expect(await db.entries.get('a')).toBeDefined();
		expect(await readCursor(db)).toBe(9);
	});

	it('still applies a page whose cursor exactly repeats the stored one', async () => {
		await applyPull(db, page({ entries: [makeEntry({ id: 'a' })], new_cursor: 5 }));
		await applyPull(db, page({ entries: [makeEntry({ id: 'b' })], new_cursor: 5 }));

		expect(await db.entries.get('b')).toBeDefined();
		expect(await readCursor(db)).toBe(5);
	});

	it('accepts a further pull after a prior one failed atomically', async () => {
		await applyPull(db, page({ entries: [makeEntry({ id: 'a' })], new_cursor: 3 }));
		const malformed = { ...makeEntry({ id: 'b' }), id: undefined } as unknown as Entry;
		await expect(applyPull(db, page({ entries: [malformed], new_cursor: 9 }))).rejects.toThrow();

		await applyPull(db, page({ entries: [makeEntry({ id: 'c' })], new_cursor: 4 }));

		expect(await readCursor(db)).toBe(4);
		expect(await db.entries.count()).toBe(2);
	});

	it('upserts prompts and advances the cursor once', async () => {
		await applyPull(
			db,
			page({
				prompts: [makePrompt({ id: 'p1' }), makePrompt({ id: 'p2' })],
				new_cursor: 3
			})
		);

		expect(await db.prompts.count()).toBe(2);
		expect(await readCursor(db)).toBe(3);
	});

	it('drops prompt tombstones', async () => {
		await applyPull(db, page({ prompts: [makePrompt({ id: 'p1' })], new_cursor: 1 }));

		await applyPull(db, page({ prompt_tombstones: [{ id: 'p1', rev: 2 }], new_cursor: 2 }));

		expect(await db.prompts.get('p1')).toBeUndefined();
	});

	it('mirrors nested attachments', async () => {
		await applyPull(
			db,
			page({
				entries: [
					makeEntry({
						id: 'e1',
						attachments: [
							makeAttachment({ id: 'a1', position: 0 }),
							makeAttachment({ id: 'a2', position: 1 })
						]
					})
				],
				new_cursor: 1
			})
		);

		const entry = await db.entries.get('e1');
		expect(entry?.attachments).toHaveLength(2);
		expect(entry?.attachments[0].id).toBe('a1');
		expect(entry?.attachments[1].id).toBe('a2');
	});

	it('replaces the attachment array wholesale', async () => {
		await applyPull(
			db,
			page({
				entries: [
					makeEntry({
						id: 'e1',
						attachments: [
							makeAttachment({ id: 'a1', position: 0 }),
							makeAttachment({ id: 'a2', position: 1 })
						]
					})
				],
				new_cursor: 1
			})
		);

		await applyPull(
			db,
			page({
				entries: [
					makeEntry({
						id: 'e1',
						attachments: [makeAttachment({ id: 'a1', position: 0 })]
					})
				],
				new_cursor: 2
			})
		);

		const entry = await db.entries.get('e1');
		expect(entry?.attachments).toHaveLength(1);
		expect(entry?.attachments[0].id).toBe('a1');
	});

	it('mirror stores no blobs', async () => {
		await applyPull(
			db,
			page({
				entries: [
					makeEntry({
						id: 'e1',
						attachments: [makeAttachment({ id: 'a1' })]
					})
				],
				new_cursor: 1
			})
		);

		// Enumerate all table names
		const tableNames = db.tables.map((t) => t.name);
		expect(tableNames).not.toContain('blobs');
		expect(tableNames).not.toContain('attachment_blobs');

		// Verify the entry is JSON-serializable (no Blob/ArrayBuffer)
		const entry = await db.entries.get('e1');
		expect(() => JSON.stringify(entry)).not.toThrow();
		expect(entry?.attachments[0]).toEqual(
			expect.objectContaining({
				id: 'a1',
				kind: 'photo',
				mime: expect.any(String),
				sha256: expect.any(String),
				size_bytes: expect.any(Number)
			})
		);
	});

	it('applies entries and prompts atomically with the cursor (stale page dropped whole)', async () => {
		await applyPull(
			db,
			page({
				entries: [makeEntry({ id: 'a' })],
				prompts: [makePrompt({ id: 'p1' })],
				new_cursor: 5
			})
		);

		// A page whose cursor moves backward is stale and must leave every store untouched.
		await applyPull(
			db,
			page({
				entries: [makeEntry({ id: 'b' })],
				prompts: [makePrompt({ id: 'p2' })],
				new_cursor: 2
			})
		);

		expect(await db.entries.count()).toBe(1);
		expect(await db.prompts.count()).toBe(1);
		expect(await readCursor(db)).toBe(5);
	});

	it('a malformed prompt row rolls back the entries store too, not just prompts', async () => {
		// The reverse direction of the entry-only atomicity test above: the transaction now
		// spans entries+prompts+meta, so a failure on the prompts side must not leave a
		// same-page entry committed while the cursor stays behind it.
		await applyPull(db, page({ entries: [makeEntry({ id: 'a' })], new_cursor: 3 }));
		const malformedPrompt = { ...makePrompt({ id: 'p-bad' }), id: undefined } as unknown as Prompt;

		await expect(
			applyPull(
				db,
				page({
					entries: [makeEntry({ id: 'b' })],
					prompts: [malformedPrompt],
					new_cursor: 9
				})
			)
		).rejects.toThrow();

		expect(await readCursor(db)).toBe(3);
		expect(await db.entries.count()).toBe(1);
		expect(await db.entries.get('b')).toBeUndefined();
		expect(await db.prompts.count()).toBe(0);
	});
});
