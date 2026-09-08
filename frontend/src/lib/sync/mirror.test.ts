import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import type { Entry } from '$lib/api/entries';
import type { Prompt } from '$lib/api/prompts';
import { type EvertoldDb, toMirrorEntry } from '$lib/sync/db';
import {
	applyPull,
	confirmedFacts,
	entryReactions,
	flushDeferredPulls,
	getMirrorEntry,
	getMirrorPrompt,
	listAllMirrorEntries,
	listAllMirrorReactions,
	listConflicts,
	listMirrorEntries,
	listMirrorFacts,
	markConflictResolved,
	offeredPrompt,
	pilePrompts,
	publicQuestionsAbout,
	publicQuestionsFor,
	putEntry,
	putFact,
	putPrompt,
	putReaction,
	type PullResponse,
	readCursor,
	reactionFor,
	wipeMirror
} from '$lib/sync/mirror';
import { ack, enqueue, pendingCount } from '$lib/sync/outbox';
import {
	freshDb,
	makeAttachment,
	makeEntry,
	makeFact,
	makePrompt,
	makeReaction
} from '$lib/sync/test-helpers';

/**
 * The mirror is disposable, but only as long as the cursor never runs ahead of the rows it
 * claims to cover: a gap there means the server stops resending entries the device never
 * stored, and a memory disappears with no error anywhere. Hence the atomicity test.
 */

let db: EvertoldDb;

beforeEach(() => {
	db = freshDb();
});

afterEach(async () => {
	await db.delete();
});

function page(overrides: Partial<PullResponse> = {}): PullResponse {
	return {
		entries: [],
		prompts: [],
		facts: [],
		reactions: [],
		entry_tombstones: [],
		prompt_tombstones: [],
		fact_tombstones: [],
		reaction_tombstones: [],
		new_cursor: 0,
		has_more: false,
		...overrides
	};
}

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

/**
 * A pull landing between a local write and its push ack must never overwrite that write with
 * the server's pre-push snapshot (CLAUDE.md: "a local unsynced draft must never be silently
 * lost"; docs/BACKLOG.md #18). These pin `applyPull`'s parking behaviour and
 * `flushDeferredPulls`'s promotion of a parked row once the local op settles.
 */
describe('applyPull with a pending local write', () => {
	it('parks a pulled update for an id with an unacked local write', async () => {
		await putEntry(db, makeEntry({ id: 'a', body: 'fresh local body' }));
		await enqueue(db, { entity_id: 'a', action: 'update', payload: {} });

		await applyPull(
			db,
			page({ entries: [makeEntry({ id: 'a', body: 'stale server body' })], new_cursor: 1 })
		);

		expect((await db.entries.get('a'))?.body).toBe('fresh local body');
		expect(await readCursor(db)).toBe(1);
		expect((await db.deferredPulls.get('entry:a'))?.row).toMatchObject({
			id: 'a',
			body: 'stale server body'
		});
	});

	it('parks a pulled tombstone for an id with an unacked local write', async () => {
		await putEntry(db, makeEntry({ id: 'a', body: 'fresh local body' }));
		await enqueue(db, { entity_id: 'a', action: 'update', payload: {} });

		await applyPull(db, page({ entry_tombstones: [{ id: 'a', rev: 1 }], new_cursor: 1 }));

		expect((await db.entries.get('a'))?.body).toBe('fresh local body');
		expect((await db.deferredPulls.get('entry:a'))?.kind).toBe('tombstone');
	});

	it('still applies a pulled row for an id with no pending op', async () => {
		await applyPull(db, page({ entries: [makeEntry({ id: 'a' })], new_cursor: 1 }));

		expect(await db.entries.get('a')).toBeDefined();
		expect(await db.deferredPulls.count()).toBe(0);
	});

	it('resolves same-page tombstone-wins even when the id is deferred', async () => {
		await enqueue(db, { entity_id: 'a', action: 'update', payload: {} });

		await applyPull(
			db,
			page({
				entries: [makeEntry({ id: 'a' })],
				entry_tombstones: [{ id: 'a', rev: 1 }],
				new_cursor: 1
			})
		);

		expect((await db.deferredPulls.get('entry:a'))?.kind).toBe('tombstone');
	});

	it('parks the sibling prompt shape from the item-18 repro trace', async () => {
		await putPrompt(db, makePrompt({ id: 'p1', state: 'offered' }));
		await enqueue(db, { entity: 'prompt', entity_id: 'p1', action: 'skip', payload: {} });

		await applyPull(db, page({ prompt_tombstones: [{ id: 'p1', rev: 1 }], new_cursor: 1 }));

		expect((await db.prompts.get('p1'))?.state).toBe('offered');
	});

	it('flushDeferredPulls promotes a parked put once its local op is acked', async () => {
		await putEntry(db, makeEntry({ id: 'a', body: 'local' }));
		const op = await enqueue(db, { entity_id: 'a', action: 'update', payload: {} });
		await applyPull(db, page({ entries: [makeEntry({ id: 'a', body: 'server' })], new_cursor: 1 }));

		await ack(db, [op.op_id]);
		await flushDeferredPulls(db, ['a']);

		expect((await db.entries.get('a'))?.body).toBe('server');
		expect(await db.deferredPulls.get('entry:a')).toBeUndefined();
	});

	it('leaves a row parked when a fresh local write coalesced in after the ack', async () => {
		await putEntry(db, makeEntry({ id: 'a', body: 'local' }));
		const op = await enqueue(db, { entity_id: 'a', action: 'update', payload: {} });
		await applyPull(db, page({ entries: [makeEntry({ id: 'a', body: 'server' })], new_cursor: 1 }));
		await ack(db, [op.op_id]);

		// A second local write coalesced in before the flush ran.
		await enqueue(db, { entity_id: 'a', action: 'update', payload: { body: 'newer local' } });
		await flushDeferredPulls(db, ['a']);

		expect((await db.entries.get('a'))?.body).toBe('local');
		expect(await db.deferredPulls.get('entry:a')).toBeDefined();
	});

	// `applyDeferredRow`'s dispatch is a hand-written switch, one case per entity, each calling
	// its own `toMirror*`/table pair. Only 'entry' and 'prompt' are exercised above (handoff
	// risk area #3); a copy-paste mistake in the 'fact' or 'reaction' case -- e.g. wiring fact's
	// case to `toMirrorReaction` -- would not surface anywhere else, since `applyEntityPage`'s
	// own tests never call `flushDeferredPulls`.
	it('promotes a parked fact put through flushDeferredPulls', async () => {
		await putFact(db, makeFact({ id: 'f1', name: 'local name' }));
		const op = await enqueue(db, {
			entity: 'fact',
			entity_id: 'f1',
			action: 'update',
			payload: {}
		});
		await applyPull(
			db,
			page({ facts: [makeFact({ id: 'f1', name: 'server name' })], new_cursor: 1 })
		);

		await ack(db, [op.op_id]);
		await flushDeferredPulls(db, ['f1']);

		expect((await db.facts.get('f1'))?.name).toBe('server name');
		expect(await db.deferredPulls.get('fact:f1')).toBeUndefined();
	});

	it('promotes a parked reaction put through flushDeferredPulls', async () => {
		await putReaction(db, makeReaction({ id: 'r1', emoji: '❤️' }));
		const op = await enqueue(db, {
			entity: 'reaction',
			entity_id: 'r1',
			action: 'update',
			payload: {}
		});
		await applyPull(
			db,
			page({ reactions: [makeReaction({ id: 'r1', emoji: '😂' })], new_cursor: 1 })
		);

		await ack(db, [op.op_id]);
		await flushDeferredPulls(db, ['r1']);

		expect((await db.reactions.get('r1'))?.emoji).toBe('😂');
		expect(await db.deferredPulls.get('reaction:r1')).toBeUndefined();
	});
});

describe('toMirrorEntry', () => {
	it('treats a missing deleted_at as deleted (documented limitation -- the wire type guarantees this cannot happen)', () => {
		const malformed = { ...makeEntry(), deleted_at: undefined } as unknown as Entry;

		expect(toMirrorEntry(malformed).is_deleted).toBe(1);
	});
});

describe('getMirrorEntry', () => {
	it('returns undefined for an id that was never pulled', async () => {
		expect(await getMirrorEntry(db, 'nope')).toBeUndefined();
	});

	it('returns the row for an id that exists', async () => {
		await applyPull(db, page({ entries: [makeEntry({ id: 'a' })], new_cursor: 1 }));

		expect((await getMirrorEntry(db, 'a'))?.id).toBe('a');
	});
});

describe('listMirrorEntries', () => {
	const live = makeEntry({ id: 'live', created_at: '2026-02-01T00:00:00Z' });
	const trashed = makeEntry({ id: 'trashed', deleted_at: '2026-02-02T00:00:00Z' });
	const conflict = makeEntry({ id: 'conflict', conflict_of_entry_id: 'live' });

	beforeEach(async () => {
		await applyPull(db, page({ entries: [live, trashed, conflict], new_cursor: 1 }));
	});

	it('excludes trashed and conflict rows', async () => {
		const rows = await listMirrorEntries(db, 'journal-1');
		expect(rows.map((row) => row.id)).toEqual(['live']);
	});

	it('returns only the trash when trashed is true', async () => {
		const rows = await listMirrorEntries(db, 'journal-1', { trashed: true });
		expect(rows.map((row) => row.id)).toEqual(['trashed']);
	});

	it('orders newest-written first', async () => {
		await applyPull(
			db,
			page({
				entries: [
					makeEntry({ id: 'oldest', created_at: '2026-01-01T00:00:00Z' }),
					makeEntry({ id: 'newest', created_at: '2026-03-01T00:00:00Z' }),
					makeEntry({ id: 'middle', created_at: '2026-02-15T00:00:00Z' })
				],
				new_cursor: 2
			})
		);

		const rows = await listMirrorEntries(db, 'journal-1');
		expect(rows.map((row) => row.id)).toEqual(['newest', 'middle', 'live', 'oldest']);
	});

	it('excludes entries belonging to a different journal', async () => {
		await applyPull(
			db,
			page({ entries: [makeEntry({ id: 'other', journal_id: 'journal-2' })], new_cursor: 2 })
		);

		const rows = await listMirrorEntries(db, 'journal-1');
		expect(rows.map((row) => row.id)).toEqual(['live']);
	});

	it('returns an empty array for a journal with no entries', async () => {
		expect(await listMirrorEntries(db, 'no-such-journal')).toEqual([]);
	});
});

describe('listAllMirrorEntries', () => {
	it('is empty for an empty mirror', async () => {
		expect(await listAllMirrorEntries(db)).toEqual([]);
	});

	it('spans every journal the device has pulled, not just one', async () => {
		await applyPull(
			db,
			page({
				entries: [
					makeEntry({ id: 'a', journal_id: 'journal-1' }),
					makeEntry({ id: 'b', journal_id: 'journal-2' })
				],
				new_cursor: 1
			})
		);

		const rows = await listAllMirrorEntries(db);
		expect(rows.map((row) => row.id).sort()).toEqual(['a', 'b']);
	});

	it('orders newest-written first across journals, with an id tiebreak', async () => {
		const tied = '2026-05-01T00:00:00.000Z';
		await applyPull(
			db,
			page({
				entries: [
					makeEntry({ id: 'aaa', journal_id: 'journal-1', created_at: tied }),
					makeEntry({ id: 'zzz', journal_id: 'journal-2', created_at: tied }),
					makeEntry({
						id: 'older',
						journal_id: 'journal-2',
						created_at: '2026-04-01T00:00:00Z'
					})
				],
				new_cursor: 1
			})
		);

		const rows = await listAllMirrorEntries(db);
		expect(rows.map((row) => row.id)).toEqual(['zzz', 'aaa', 'older']);
	});

	it('excludes soft-deleted rows regardless of which journal they belong to', async () => {
		await applyPull(
			db,
			page({
				entries: [
					makeEntry({ id: 'live', journal_id: 'journal-1' }),
					makeEntry({
						id: 'trashed',
						journal_id: 'journal-2',
						deleted_at: '2026-02-02T00:00:00Z'
					})
				],
				new_cursor: 1
			})
		);

		expect((await listAllMirrorEntries(db)).map((row) => row.id)).toEqual(['live']);
	});

	it('excludes an unresolved conflict copy but includes one this device has resolved', async () => {
		await applyPull(
			db,
			page({
				entries: [
					makeEntry({ id: 'live', journal_id: 'journal-1' }),
					makeEntry({
						id: 'unresolved-conflict',
						journal_id: 'journal-1',
						conflict_of_entry_id: 'live'
					}),
					makeEntry({
						id: 'resolved-conflict',
						journal_id: 'journal-2',
						conflict_of_entry_id: 'live'
					})
				],
				new_cursor: 1
			})
		);
		await markConflictResolved(db, 'resolved-conflict');

		const ids = (await listAllMirrorEntries(db)).map((row) => row.id);
		expect(ids).toContain('live');
		expect(ids).toContain('resolved-conflict');
		expect(ids).not.toContain('unresolved-conflict');
	});

	it('does not filter by status — a mirrored draft still counts, unlike feedItems', async () => {
		// Belt-and-braces lives in `viewer/feed.ts`'s `feedItems`, not here: this function's own
		// contract is "live rows", not "published rows". A person who both writes and views
		// mirrors their own drafts, and this is the query their feed's `highestRev` reads from.
		await applyPull(
			db,
			page({
				entries: [makeEntry({ id: 'draft', journal_id: 'journal-1', status: 'draft' })],
				new_cursor: 1
			})
		);

		expect((await listAllMirrorEntries(db)).map((row) => row.id)).toEqual(['draft']);
	});
});

describe('listConflicts', () => {
	it('returns only conflict copies, newest first', async () => {
		await applyPull(
			db,
			page({
				entries: [
					makeEntry({ id: 'live' }),
					makeEntry({
						id: 'older-conflict',
						conflict_of_entry_id: 'live',
						created_at: '2026-01-05T00:00:00Z'
					}),
					makeEntry({
						id: 'newer-conflict',
						conflict_of_entry_id: 'live',
						created_at: '2026-01-09T00:00:00Z'
					})
				],
				new_cursor: 1
			})
		);

		const rows = await listConflicts(db, 'journal-1');
		expect(rows.map((row) => row.id)).toEqual(['newer-conflict', 'older-conflict']);
	});

	it('returns an empty array when there are no conflict copies', async () => {
		await applyPull(db, page({ entries: [makeEntry({ id: 'live' })], new_cursor: 1 }));

		expect(await listConflicts(db, 'journal-1')).toEqual([]);
	});
});

describe('pilePrompts', () => {
	it('excludes trashed and answered/offered/skipped prompts', async () => {
		await applyPull(
			db,
			page({
				prompts: [
					makePrompt({ id: 'pile', state: 'pile' }),
					makePrompt({ id: 'snoozed', state: 'snoozed' }),
					makePrompt({ id: 'offered', state: 'offered' }),
					makePrompt({ id: 'answered', state: 'answered' }),
					makePrompt({ id: 'trashed', deleted_at: '2026-02-02T00:00:00Z' })
				],
				new_cursor: 1
			})
		);

		const rows = await pilePrompts(db, 'journal-1');
		expect(rows.map((row) => row.id).sort()).toEqual(['pile', 'snoozed']);
	});

	it('sorts custom prompts before reservoir ones, then by position', async () => {
		await applyPull(
			db,
			page({
				prompts: [
					makePrompt({ id: 'reservoir-0', source: 'reservoir', position: 0 }),
					makePrompt({ id: 'custom-1', source: 'custom', position: 1 }),
					makePrompt({ id: 'custom-0', source: 'custom', position: 0 })
				],
				new_cursor: 1
			})
		);

		const rows = await pilePrompts(db, 'journal-1');
		expect(rows.map((row) => row.id)).toEqual(['custom-0', 'custom-1', 'reservoir-0']);
	});

	it('excludes prompts belonging to a different journal', async () => {
		await applyPull(
			db,
			page({ prompts: [makePrompt({ id: 'other', journal_id: 'journal-2' })], new_cursor: 1 })
		);

		expect(await pilePrompts(db, 'journal-1')).toEqual([]);
	});

	it('returns an empty array for a journal with no prompts at all', async () => {
		expect(await pilePrompts(db, 'no-such-journal')).toEqual([]);
	});

	it('orders an all-custom pile by position alone', async () => {
		await applyPull(
			db,
			page({
				prompts: [
					makePrompt({ id: 'c2', source: 'custom', position: 2 }),
					makePrompt({ id: 'c0', source: 'custom', position: 0 }),
					makePrompt({ id: 'c1', source: 'custom', position: 1 })
				],
				new_cursor: 1
			})
		);

		expect((await pilePrompts(db, 'journal-1')).map((p) => p.id)).toEqual(['c0', 'c1', 'c2']);
	});

	it('orders an all-reservoir pile by position alone', async () => {
		await applyPull(
			db,
			page({
				prompts: [
					makePrompt({ id: 'r2', source: 'reservoir', position: 2 }),
					makePrompt({ id: 'r0', source: 'reservoir', position: 0 }),
					makePrompt({ id: 'r1', source: 'reservoir', position: 1 })
				],
				new_cursor: 1
			})
		);

		expect((await pilePrompts(db, 'journal-1')).map((p) => p.id)).toEqual(['r0', 'r1', 'r2']);
	});

	it('breaks a position tie within one source by created_at', async () => {
		await applyPull(
			db,
			page({
				prompts: [
					makePrompt({
						id: 'newer',
						source: 'reservoir',
						position: 0,
						created_at: '2026-01-05T00:00:00Z'
					}),
					makePrompt({
						id: 'older',
						source: 'reservoir',
						position: 0,
						created_at: '2026-01-01T00:00:00Z'
					})
				],
				new_cursor: 1
			})
		);

		expect((await pilePrompts(db, 'journal-1')).map((p) => p.id)).toEqual(['older', 'newer']);
	});

	it('preserves insertion order when position and created_at both tie', async () => {
		// Pins the current behaviour: the comparator returns 0 for a full tie, and JS's
		// stable sort then leaves the pre-sort (query) order untouched. Not a documented
		// contract, but worth a test so a future change to this comparator is a deliberate
		// choice, not an accidental reorder.
		const tied = { position: 0, created_at: '2026-01-01T00:00:00Z' } as const;
		await applyPull(
			db,
			page({
				prompts: [
					makePrompt({ id: 'first', source: 'reservoir', ...tied }),
					makePrompt({ id: 'second', source: 'reservoir', ...tied })
				],
				new_cursor: 1
			})
		);

		const rows = await pilePrompts(db, 'journal-1');
		expect(rows.map((p) => p.id)).toEqual(['first', 'second']);
	});

	it('treats a followup prompt the same as reservoir, not as custom', async () => {
		await applyPull(
			db,
			page({
				prompts: [
					makePrompt({ id: 'followup-0', source: 'followup', position: 0 }),
					makePrompt({ id: 'custom-0', source: 'custom', position: 0 })
				],
				new_cursor: 1
			})
		);

		// If followup were ever treated as custom this would come back ['followup-0', 'custom-0'].
		expect((await pilePrompts(db, 'journal-1')).map((p) => p.id)).toEqual([
			'custom-0',
			'followup-0'
		]);
	});
});

describe('publicQuestionsAbout', () => {
	it('returns only public rows for that entry', async () => {
		await applyPull(
			db,
			page({
				prompts: [
					makePrompt({
						id: 'public-x',
						about_entry_id: 'entry-x',
						visibility: 'public',
						author_person_id: 'ruth'
					}),
					makePrompt({
						id: 'private-x',
						about_entry_id: 'entry-x',
						visibility: 'private',
						author_person_id: 'ruth'
					}),
					makePrompt({
						id: 'public-y',
						about_entry_id: 'entry-y',
						visibility: 'public',
						author_person_id: 'ruth'
					})
				],
				new_cursor: 1
			})
		);

		const rows = await publicQuestionsAbout(db, 'entry-x', null);
		expect(rows.map((row) => row.id)).toEqual(['public-x']);
	});

	it("excludes the reader's own", async () => {
		await applyPull(
			db,
			page({
				prompts: [
					makePrompt({
						id: 'mine',
						about_entry_id: 'entry-x',
						visibility: 'public',
						author_person_id: 'ruth'
					}),
					makePrompt({
						id: 'theirs',
						about_entry_id: 'entry-x',
						visibility: 'public',
						author_person_id: 'mary'
					})
				],
				new_cursor: 1
			})
		);

		const rows = await publicQuestionsAbout(db, 'entry-x', 'ruth');
		expect(rows.map((row) => row.id)).toEqual(['theirs']);
	});

	it('excludes tombstoned and template rows', async () => {
		await applyPull(
			db,
			page({
				prompts: [
					makePrompt({
						id: 'trashed',
						about_entry_id: 'entry-x',
						visibility: 'public',
						author_person_id: 'mary',
						deleted_at: '2026-02-02T00:00:00Z'
					}),
					makePrompt({
						id: 'template',
						about_entry_id: 'entry-x',
						visibility: 'public',
						author_person_id: 'mary',
						state: 'template'
					})
				],
				new_cursor: 1
			})
		);

		expect(await publicQuestionsAbout(db, 'entry-x', null)).toEqual([]);
	});

	it('excludes an authorless row', async () => {
		await applyPull(
			db,
			page({
				prompts: [
					makePrompt({
						id: 'authorless',
						about_entry_id: 'entry-x',
						visibility: 'public',
						author_person_id: null
					})
				],
				new_cursor: 1
			})
		);

		expect(await publicQuestionsAbout(db, 'entry-x', null)).toEqual([]);
	});

	it('is newest first', async () => {
		await applyPull(
			db,
			page({
				prompts: [
					makePrompt({
						id: 'oldest',
						about_entry_id: 'entry-x',
						visibility: 'public',
						author_person_id: 'mary',
						created_at: '2026-01-01T00:00:00Z'
					}),
					makePrompt({
						id: 'newest',
						about_entry_id: 'entry-x',
						visibility: 'public',
						author_person_id: 'mary',
						created_at: '2026-03-01T00:00:00Z'
					}),
					makePrompt({
						id: 'middle',
						about_entry_id: 'entry-x',
						visibility: 'public',
						author_person_id: 'mary',
						created_at: '2026-02-01T00:00:00Z'
					})
				],
				new_cursor: 1
			})
		);

		const rows = await publicQuestionsAbout(db, 'entry-x', null);
		expect(rows.map((row) => row.id)).toEqual(['newest', 'middle', 'oldest']);
	});

	it("excludes a row that is both the reader's own and tombstoned", async () => {
		// The four filter clauses are independent ANDs, so this is not a real ordering hazard in
		// the implementation — but it is the one combination the existing suite never actually
		// exercises together, and the handoff named it directly (risk area #1).
		await applyPull(
			db,
			page({
				prompts: [
					makePrompt({
						id: 'mine-trashed',
						about_entry_id: 'entry-x',
						visibility: 'public',
						author_person_id: 'ruth',
						deleted_at: '2026-02-02T00:00:00Z'
					})
				],
				new_cursor: 1
			})
		);

		expect(await publicQuestionsAbout(db, 'entry-x', 'ruth')).toEqual([]);
	});

	it('leaves a private question about the same entry out entirely', async () => {
		// The compound `[about_entry_id+visibility]` index is queried with a literal 'public' —
		// a private question about the identical entry must never surface here even indirectly.
		await applyPull(
			db,
			page({
				prompts: [
					makePrompt({
						id: 'private-x',
						about_entry_id: 'entry-x',
						visibility: 'private',
						author_person_id: 'mary'
					})
				],
				new_cursor: 1
			})
		);

		expect(await publicQuestionsAbout(db, 'entry-x', null)).toEqual([]);
	});
});

describe('publicQuestionsFor', () => {
	it('scopes to one journal', async () => {
		await applyPull(
			db,
			page({
				prompts: [
					makePrompt({
						id: 'here',
						journal_id: 'journal-1',
						visibility: 'public',
						author_person_id: 'mary'
					}),
					makePrompt({
						id: 'elsewhere',
						journal_id: 'journal-2',
						visibility: 'public',
						author_person_id: 'mary'
					})
				],
				new_cursor: 1
			})
		);

		const rows = await publicQuestionsFor(db, 'journal-1', null);
		expect(rows.map((row) => row.id)).toEqual(['here']);
	});

	// The four remaining tests below have no counterpart in the original phase-5 handoff for
	// this function — only 'scopes to one journal' shipped. `publicQuestionsFor` shares its
	// entire filter body with `publicQuestionsAbout` (self-exclude, tombstone/template,
	// authorless, private-visibility-via-compound-index, ordering), but that sharing was never
	// actually verified for this half of the pair.

	it("excludes the reader's own", async () => {
		await applyPull(
			db,
			page({
				prompts: [
					makePrompt({
						id: 'mine',
						journal_id: 'journal-1',
						visibility: 'public',
						author_person_id: 'ruth'
					}),
					makePrompt({
						id: 'theirs',
						journal_id: 'journal-1',
						visibility: 'public',
						author_person_id: 'mary'
					})
				],
				new_cursor: 1
			})
		);

		const rows = await publicQuestionsFor(db, 'journal-1', 'ruth');
		expect(rows.map((row) => row.id)).toEqual(['theirs']);
	});

	it('excludes tombstoned, template and authorless rows, and a private sibling', async () => {
		await applyPull(
			db,
			page({
				prompts: [
					makePrompt({
						id: 'trashed',
						journal_id: 'journal-1',
						visibility: 'public',
						author_person_id: 'mary',
						deleted_at: '2026-02-02T00:00:00Z'
					}),
					makePrompt({
						id: 'template',
						journal_id: 'journal-1',
						visibility: 'public',
						author_person_id: 'mary',
						state: 'template'
					}),
					makePrompt({
						id: 'authorless',
						journal_id: 'journal-1',
						visibility: 'public',
						author_person_id: null
					}),
					makePrompt({
						id: 'private',
						journal_id: 'journal-1',
						visibility: 'private',
						author_person_id: 'mary'
					})
				],
				new_cursor: 1
			})
		);

		expect(await publicQuestionsFor(db, 'journal-1', null)).toEqual([]);
	});

	it("excludes a row that is both the reader's own and tombstoned", async () => {
		await applyPull(
			db,
			page({
				prompts: [
					makePrompt({
						id: 'mine-trashed',
						journal_id: 'journal-1',
						visibility: 'public',
						author_person_id: 'ruth',
						deleted_at: '2026-02-02T00:00:00Z'
					})
				],
				new_cursor: 1
			})
		);

		expect(await publicQuestionsFor(db, 'journal-1', 'ruth')).toEqual([]);
	});

	it('is newest first', async () => {
		await applyPull(
			db,
			page({
				prompts: [
					makePrompt({
						id: 'oldest',
						journal_id: 'journal-1',
						visibility: 'public',
						author_person_id: 'mary',
						created_at: '2026-01-01T00:00:00Z'
					}),
					makePrompt({
						id: 'newest',
						journal_id: 'journal-1',
						visibility: 'public',
						author_person_id: 'mary',
						created_at: '2026-03-01T00:00:00Z'
					}),
					makePrompt({
						id: 'middle',
						journal_id: 'journal-1',
						visibility: 'public',
						author_person_id: 'mary',
						created_at: '2026-02-01T00:00:00Z'
					})
				],
				new_cursor: 1
			})
		);

		const rows = await publicQuestionsFor(db, 'journal-1', null);
		expect(rows.map((row) => row.id)).toEqual(['newest', 'middle', 'oldest']);
	});
});

describe('offeredPrompt', () => {
	it('returns the newest offered prompt', async () => {
		await applyPull(
			db,
			page({
				prompts: [
					makePrompt({ id: 'older', state: 'offered', offered_at: '2026-01-01T00:00:00Z' }),
					makePrompt({ id: 'newer', state: 'offered', offered_at: '2026-01-05T00:00:00Z' })
				],
				new_cursor: 1
			})
		);

		expect((await offeredPrompt(db, 'journal-1'))?.id).toBe('newer');
	});

	it('returns undefined when nothing is offered', async () => {
		await applyPull(db, page({ prompts: [makePrompt({ state: 'pile' })], new_cursor: 1 }));

		expect(await offeredPrompt(db, 'journal-1')).toBeUndefined();
	});

	it('breaks an offered_at tie by insertion order (stable sort, no crash)', async () => {
		const tiedAt = '2026-01-01T00:00:00Z';
		await applyPull(
			db,
			page({
				prompts: [
					makePrompt({ id: 'first', state: 'offered', offered_at: tiedAt }),
					makePrompt({ id: 'second', state: 'offered', offered_at: tiedAt })
				],
				new_cursor: 1
			})
		);

		const winner = await offeredPrompt(db, 'journal-1');
		expect(['first', 'second']).toContain(winner?.id);
	});

	it('does not crash on an offered prompt with a null offered_at, and still returns it alone', async () => {
		await applyPull(
			db,
			page({
				prompts: [makePrompt({ id: 'malformed-offered', state: 'offered', offered_at: null })],
				new_cursor: 1
			})
		);

		expect((await offeredPrompt(db, 'journal-1'))?.id).toBe('malformed-offered');
	});
});

describe('getMirrorPrompt', () => {
	it('returns undefined for an id that was never pulled', async () => {
		expect(await getMirrorPrompt(db, 'nope')).toBeUndefined();
	});

	it('returns the row for an id that exists', async () => {
		await applyPull(db, page({ prompts: [makePrompt({ id: 'p1' })], new_cursor: 1 }));

		expect((await getMirrorPrompt(db, 'p1'))?.id).toBe('p1');
	});
});

describe('facts in the mirror', () => {
	it('writes facts and advances the cursor', async () => {
		await applyPull(
			db,
			page({ facts: [makeFact({ id: 'f1' }), makeFact({ id: 'f2' })], new_cursor: 4 })
		);

		expect(await db.facts.count()).toBe(2);
		expect(await readCursor(db)).toBe(4);
	});

	it('deletes tombstoned facts', async () => {
		await applyPull(db, page({ facts: [makeFact({ id: 'f1' })], new_cursor: 1 }));

		await applyPull(db, page({ fact_tombstones: [{ id: 'f1', rev: 2 }], new_cursor: 2 }));

		expect(await db.facts.get('f1')).toBeUndefined();
	});

	it('drops a stale page without touching facts', async () => {
		await applyPull(db, page({ facts: [makeFact({ id: 'f1' })], new_cursor: 9 }));
		// A slower, stale pull landing after a newer one: its tombstone must not erase a row
		// the newer page confirmed as live.
		await applyPull(db, page({ fact_tombstones: [{ id: 'f1', rev: 1 }], new_cursor: 3 }));

		expect(await db.facts.get('f1')).toBeDefined();
		expect(await readCursor(db)).toBe(9);
	});

	it('a malformed fact row rolls back the whole page', async () => {
		await applyPull(db, page({ facts: [makeFact({ id: 'f1' })], new_cursor: 3 }));
		const malformed = { ...makeFact({ id: 'bad' }), id: undefined } as unknown as ReturnType<
			typeof makeFact
		>;

		await expect(
			applyPull(db, page({ entries: [makeEntry({ id: 'e2' })], facts: [malformed], new_cursor: 9 }))
		).rejects.toThrow();

		expect(await readCursor(db)).toBe(3);
		expect(await db.entries.get('e2')).toBeUndefined();
		expect(await db.facts.count()).toBe(1);
	});

	it('listMirrorFacts orders role holders first, then relation, then name', async () => {
		await applyPull(
			db,
			page({
				facts: [
					makeFact({ id: 'sib-b', relation: 'sibling', name: 'Bob' }),
					makeFact({ id: 'sib-a', relation: 'sibling', name: 'Ann' }),
					makeFact({ id: 'self', role: 'self', name: 'Nan' }),
					makeFact({ id: 'child', relation: 'child', name: 'Zoe' }),
					makeFact({ id: 'trashed', name: 'gone', deleted_at: '2026-02-02T00:00:00Z' })
				],
				new_cursor: 1
			})
		);

		const rows = await listMirrorFacts(db, 'journal-1');
		expect(rows.map((row) => row.id)).toEqual(['self', 'child', 'sib-a', 'sib-b']);
	});

	it('confirmedFacts excludes suggestions and tombstones', async () => {
		await applyPull(
			db,
			page({
				facts: [
					makeFact({ id: 'confirmed', name: 'A', status: 'confirmed' }),
					makeFact({ id: 'suggested', name: 'B', status: 'suggested' }),
					makeFact({ id: 'deleted', name: 'C', deleted_at: '2026-02-02T00:00:00Z' })
				],
				new_cursor: 1
			})
		);

		const rows = await confirmedFacts(db, 'journal-1');
		expect(rows.map((row) => row.id)).toEqual(['confirmed']);
	});

	it('excludes facts belonging to a different journal', async () => {
		await applyPull(
			db,
			page({ facts: [makeFact({ id: 'other', journal_id: 'journal-2' })], new_cursor: 1 })
		);

		expect(await listMirrorFacts(db, 'journal-1')).toEqual([]);
	});
});

describe('reactions in the mirror', () => {
	it('applyPull stores reactions', async () => {
		await applyPull(db, page({ reactions: [makeReaction({ id: 'r1' })], new_cursor: 1 }));

		const row = await db.reactions.get('r1');
		expect(row?.is_deleted).toBe(0);
	});

	it('applyPull drops tombstoned reactions', async () => {
		await applyPull(db, page({ reactions: [makeReaction({ id: 'r1' })], new_cursor: 1 }));

		await applyPull(db, page({ reaction_tombstones: [{ id: 'r1', rev: 2 }], new_cursor: 2 }));

		expect(await db.reactions.get('r1')).toBeUndefined();
	});

	it('applyPull is atomic across four stores', async () => {
		await applyPull(db, page({ reactions: [makeReaction({ id: 'r1' })], new_cursor: 3 }));
		const malformed = { ...makeReaction({ id: 'r2' }), id: undefined } as unknown as ReturnType<
			typeof makeReaction
		>;

		await expect(applyPull(db, page({ reactions: [malformed], new_cursor: 9 }))).rejects.toThrow();

		expect(await readCursor(db)).toBe(3);
		expect(await db.reactions.count()).toBe(1);
	});

	it('applyPull ignores a stale page', async () => {
		await applyPull(db, page({ reactions: [makeReaction({ id: 'r1' })], new_cursor: 9 }));
		await applyPull(db, page({ reaction_tombstones: [{ id: 'r1', rev: 1 }], new_cursor: 3 }));

		expect(await db.reactions.get('r1')).toBeDefined();
		expect(await readCursor(db)).toBe(9);
	});

	it('entryReactions returns live rows oldest first', async () => {
		await applyPull(
			db,
			page({
				reactions: [
					makeReaction({ id: 'newer', created_at: '2026-01-02T00:00:00Z' }),
					makeReaction({ id: 'older', created_at: '2026-01-01T00:00:00Z' }),
					makeReaction({
						id: 'tombstoned',
						deleted_at: '2026-01-03T00:00:00Z'
					})
				],
				new_cursor: 1
			})
		);

		const rows = await entryReactions(db, 'entry-1');
		expect(rows.map((row) => row.id)).toEqual(['older', 'newer']);
	});

	it('reactionFor finds a tombstoned row', async () => {
		await applyPull(
			db,
			page({
				reactions: [makeReaction({ id: 'r1', deleted_at: '2026-01-02T00:00:00Z' })],
				new_cursor: 1
			})
		);

		const row = await reactionFor(db, 'entry-1', 'person-1', '❤️');
		expect(row?.id).toBe('r1');
	});

	it('reactionFor returns undefined when no row exists for the triple', async () => {
		expect(await reactionFor(db, 'entry-1', 'person-1', '❤️')).toBeUndefined();
	});

	it('entryReactions returns an empty array for an entry with no reactions', async () => {
		await applyPull(db, page({ reactions: [makeReaction({ id: 'r1' })], new_cursor: 1 }));

		expect(await entryReactions(db, 'entry-with-no-reactions')).toEqual([]);
	});

	it('entryReactions returns an empty array when every row is tombstoned', async () => {
		await applyPull(
			db,
			page({
				reactions: [makeReaction({ id: 'r1', deleted_at: '2026-01-03T00:00:00Z' })],
				new_cursor: 1
			})
		);

		expect(await entryReactions(db, 'entry-1')).toEqual([]);
	});

	it('listAllMirrorReactions returns an empty array on an empty mirror', async () => {
		expect(await listAllMirrorReactions(db)).toEqual([]);
	});

	/**
	 * The compound `[entry_id+person_id+emoji]` index is not declared `&unique` (db.ts's own
	 * comment notes this), so nothing at the Dexie layer stops two live rows from existing for
	 * one triple. This can happen for real: a pulled page (bulkPut by id) lands while a local
	 * optimistic row for the same triple is still awaiting its ack — `applyPull` and
	 * `putReaction`/`dropReaction` never check each other. Documenting current behaviour, not
	 * asserting it is correct: `reactionFor`'s `.first()` picks one arbitrarily, and
	 * `entryReactions` — what the entry's reaction bar renders from — shows both, i.e. the same
	 * person appears to have reacted with the same emoji twice.
	 */
	it('two live rows for the same triple both surface — the compound index is not enforced client-side', async () => {
		await putReaction(db, makeReaction({ id: 'optimistic-local' }));
		await putReaction(db, makeReaction({ id: 'server-pulled' }));

		const rows = await entryReactions(db, 'entry-1');
		expect(rows.map((row) => row.id).sort()).toEqual(['optimistic-local', 'server-pulled']);
	});
});

describe('wipeMirror', () => {
	it('clears rows and the cursor but keeps the outbox', async () => {
		await applyPull(db, page({ entries: [makeEntry({ id: 'a' })], new_cursor: 5 }));
		await enqueue(db, { entity_id: 'a', action: 'update', payload: { body: 'unsent' } });

		await wipeMirror(db);

		expect(await db.entries.count()).toBe(0);
		expect(await readCursor(db)).toBe(0);
		expect(await pendingCount(db)).toBe(1);
	});

	it('clears prompts too', async () => {
		await applyPull(db, page({ prompts: [makePrompt({ id: 'p1' })], new_cursor: 1 }));

		await wipeMirror(db);

		expect(await db.prompts.count()).toBe(0);
	});

	it('clears facts too', async () => {
		await applyPull(db, page({ facts: [makeFact({ id: 'f1' })], new_cursor: 1 }));

		await wipeMirror(db);

		expect(await db.facts.count()).toBe(0);
	});

	it('clears reactions and keeps the outbox', async () => {
		await applyPull(db, page({ reactions: [makeReaction({ id: 'r1' })], new_cursor: 1 }));
		await enqueue(db, { entity_id: 'a', action: 'update', payload: { body: 'unsent' } });

		await wipeMirror(db);

		expect(await db.reactions.count()).toBe(0);
		expect(await pendingCount(db)).toBe(1);
	});

	it('is safe to call on an already-empty mirror', async () => {
		await expect(wipeMirror(db)).resolves.toBeUndefined();

		expect(await db.entries.count()).toBe(0);
		expect(await readCursor(db)).toBe(0);
	});
});
