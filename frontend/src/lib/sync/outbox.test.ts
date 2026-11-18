import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import type { EvertoldDb } from '#lib/sync/db.ts';
import {
	ack,
	CLAIM_TIMEOUT_MS,
	claim,
	enqueue,
	isPending,
	pendingCount,
	pendingEntityIds,
	recordFailure
} from '#lib/sync/outbox.ts';
import { rememberAuth, type CachedAuth } from '#lib/sync/session.ts';
import { freshDb } from '#lib/sync/test-helpers.ts';

/**
 * Coalescing is the correctness core of the feature, not a size optimisation: the server
 * applies a batch sequentially, so two `update` ops on one entry that both carry the
 * original `base_rev` would make the device conflict with itself. One queued op per
 * (entity, id, action) is what prevents that — and the retained `base_rev` is what keeps the
 * conflict check meaningful against *another* device.
 */

const UUID_V7 = /^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;

let db: EvertoldDb;

beforeEach(() => {
	db = freshDb();
});

afterEach(async () => {
	await db.delete();
});

describe('enqueue', () => {
	it('creates one op with a fresh op_id', async () => {
		const op = await enqueue(db, {
			entity_id: 'entry-a',
			action: 'update',
			payload: { body: 'one' }
		});

		expect(await pendingCount(db)).toBe(1);
		expect(op.op_id).toMatch(UUID_V7);
		expect(op.attempts).toBe(0);
	});

	it('coalesces repeat updates into one row', async () => {
		const first = await enqueue(db, {
			entity_id: 'entry-a',
			action: 'update',
			payload: { body: 'one' }
		});
		await enqueue(db, { entity_id: 'entry-a', action: 'update', payload: { body: 'two' } });
		await enqueue(db, { entity_id: 'entry-a', action: 'update', payload: { body: 'three' } });

		const [op] = await claim(db);
		expect(await pendingCount(db)).toBe(1);
		expect(op.payload).toEqual({ body: 'three' });
		expect(op.op_id).toBe(first.op_id);
		expect(op.seq).toBe(first.seq);
	});

	it('keeps the original base_rev when coalescing', async () => {
		await enqueue(db, {
			entity_id: 'entry-a',
			action: 'update',
			payload: { body: 'one' },
			base_rev: 4
		});
		await enqueue(db, {
			entity_id: 'entry-a',
			action: 'update',
			payload: { body: 'two' },
			base_rev: 9
		});

		const [op] = await claim(db);
		expect(op.base_rev).toBe(4);
	});

	it('keeps different actions on one entry separate and ordered', async () => {
		await enqueue(db, { entity_id: 'entry-a', action: 'update', payload: { body: 'one' } });
		await enqueue(db, { entity_id: 'entry-a', action: 'publish', payload: {} });

		const ops = await claim(db);
		expect(ops.map((op) => op.action)).toEqual(['update', 'publish']);
	});

	it('keys the coalescing index by entity, not just entity_id + action', async () => {
		await enqueue(db, {
			entity: 'prompt',
			entity_id: 'shared-id',
			action: 'skip',
			payload: {}
		});
		await enqueue(db, {
			entity_id: 'shared-id',
			action: 'update',
			payload: { body: 'x' }
		});

		const ops = await db.outbox.toArray();
		expect(ops).toHaveLength(2);
		const promptOp = ops.find((op) => op.action === 'skip');
		expect(promptOp?.entity).toBe('prompt');
		const entryOp = ops.find((op) => op.action === 'update');
		expect(entryOp?.entity).toBe('entry');
	});

	it('does not coalesce a prompt and an entry sharing both an id and an action name', async () => {
		// The test above uses 'skip' vs 'update' -- two different actions, which would stay
		// separate even if `entity` were dropped from the compound index entirely, since the
		// tuple still differs on `action`. `create` is a legal action for both entities (ids
		// are client-minted, so an entry and a prompt landing on the same UUID is rare but
		// possible), so this is the one case that actually exercises the `entity` component
		// of `[entity+entity_id+action]` in isolation.
		await enqueue(db, {
			entity: 'entry',
			entity_id: 'collided-id',
			action: 'create',
			payload: { journal_id: 'journal-1' }
		});
		await enqueue(db, {
			entity: 'prompt',
			entity_id: 'collided-id',
			action: 'create',
			payload: { journal_id: 'journal-1', text: 'A custom question?' }
		});

		const ops = await db.outbox.toArray();
		expect(ops).toHaveLength(2);
		expect(ops.map((op) => op.entity).sort()).toEqual(['entry', 'prompt']);
		// And a genuine repeat on the *same* entity does still coalesce, proving the first
		// assertion isn't merely an artifact of two single-row inserts.
		await enqueue(db, {
			entity: 'prompt',
			entity_id: 'collided-id',
			action: 'create',
			payload: { journal_id: 'journal-1', text: 'edited before either pushed' }
		});
		expect(await pendingCount(db)).toBe(2);
	});

	it('defaults entity to entry when omitted', async () => {
		const op = await enqueue(db, { entity_id: 'entry-a', action: 'update', payload: {} });

		expect(op.entity).toBe('entry');
	});

	it('does not coalesce across entities', async () => {
		await enqueue(db, { entity_id: 'entry-a', action: 'update', payload: { body: 'one' } });
		await enqueue(db, { entity_id: 'entry-b', action: 'update', payload: { body: 'two' } });

		expect(await pendingCount(db)).toBe(2);
	});

	it('resets attempts when a failed op is enqueued again', async () => {
		const op = await enqueue(db, {
			entity_id: 'entry-a',
			action: 'update',
			payload: { body: 'one' }
		});
		await recordFailure(db, [op.op_id]);
		await recordFailure(db, [op.op_id]);

		await enqueue(db, { entity_id: 'entry-a', action: 'update', payload: { body: 'two' } });

		const ops = await claim(db);
		expect(ops).toHaveLength(1);
		expect(ops[0].attempts).toBe(0);
	});

	it('preserves an explicit base_rev of 0', async () => {
		const op = await enqueue(db, {
			entity_id: 'entry-a',
			action: 'update',
			payload: {},
			base_rev: 0
		});

		expect(op.base_rev).toBe(0);
	});

	it('round-trips a very large payload body without truncation', async () => {
		const body = 'x'.repeat(200_000);

		await enqueue(db, { entity_id: 'entry-a', action: 'update', payload: { body } });

		const [op] = await claim(db);
		expect((op.payload.body as string).length).toBe(200_000);
	});

	it.each([
		['create', { journal_id: 'journal-1' }],
		['update', { body: 'x' }],
		['publish', {}],
		['trash', {}],
		['restore', {}],
		['set_visibility', { visibility: 'private' }]
	] as const)('round-trips the %s action through enqueue and claim', async (action, payload) => {
		await enqueue(db, { entity_id: 'entry-a', action, payload });

		const [op] = await claim(db);
		expect(op.action).toBe(action);
		expect(op.payload).toEqual(payload);
	});

	it('does not silently discard a coalesced edit that arrives after the original op was claimed', async () => {
		// This is the coalescing correctness core: base_rev survival is worthless if a
		// racing edit can still be deleted out from under the outbox.
		const first = await enqueue(db, {
			entity_id: 'entry-a',
			action: 'update',
			payload: { body: 'v1' },
			base_rev: 1
		});
		const claimed = await claim(db); // the engine reads it to push over the network
		expect(claimed.map((op) => op.op_id)).toEqual([first.op_id]);

		// The Journaler keeps typing while that push is in flight; autosave enqueues again.
		const second = await enqueue(db, {
			entity_id: 'entry-a',
			action: 'update',
			payload: { body: 'v2 (never yet pushed)' },
			base_rev: 1
		});
		expect(second.op_id).not.toBe(first.op_id);

		// The in-flight push for the original op_id now settles.
		await ack(db, [first.op_id]);

		// v2 was never sent, so acking v1's op_id must not remove it -- CLAUDE.md: "a local
		// unsynced draft must never be silently lost."
		expect(await pendingCount(db)).toBe(1);
		const remaining = await claim(db);
		expect(remaining[0].payload).toEqual({ body: 'v2 (never yet pushed)' });
	});

	it('will not coalesce into a stale claimed row even though claim() would reclaim it', async () => {
		// The asymmetry is deliberate: a stale claim may still have a response in flight, and
		// ack() removes by op_id, so merging a never-pushed payload into that row could delete
		// it. An extra queued op is the cheap side of that trade.
		const first = await enqueue(db, {
			entity_id: 'entry-a',
			action: 'update',
			payload: { body: 'one' }
		});
		await claim(db);
		await db.outbox.update(first.seq as number, {
			claimed_at: Date.now() - CLAIM_TIMEOUT_MS - 1
		});

		const second = await enqueue(db, {
			entity_id: 'entry-a',
			action: 'update',
			payload: { body: 'two' }
		});

		expect(second.op_id).not.toBe(first.op_id);
		expect(await pendingCount(db)).toBe(2);
	});

	it('will not coalesce into a row claimed by a page that is gone, though claim() reclaims it', async () => {
		// The mirror image of the claim rule, and the reason `enqueue` keeps the strict test.
		// A torn-down page may still have got its request to the server, so this row's `op_id`
		// may already be answerable as `duplicate` -- merging a never-pushed payload into it
		// would let `ack` delete writing the server never saw.
		const first = await enqueue(db, {
			entity_id: 'entry-a',
			action: 'update',
			payload: { body: 'one' }
		});
		await claim(db);
		await db.outbox.update(first.seq as number, { claimed_by: 'a-page-that-is-gone' });

		const second = await enqueue(db, {
			entity_id: 'entry-a',
			action: 'update',
			payload: { body: 'two' }
		});

		expect(second.op_id).not.toBe(first.op_id);
		expect(await pendingCount(db)).toBe(2);
	});
});

describe('claim', () => {
	it('excludes already-claimed ops from a later claim', async () => {
		await enqueue(db, { entity_id: 'entry-a', action: 'update', payload: {} });

		const first = await claim(db);
		const second = await claim(db);

		expect(first).toHaveLength(1);
		expect(second).toHaveLength(0);
	});

	it('does not hand the same op to two overlapping claims', async () => {
		await enqueue(db, { entity_id: 'entry-a', action: 'update', payload: {} });
		await enqueue(db, { entity_id: 'entry-b', action: 'update', payload: {} });

		const [batch1, batch2] = await Promise.all([claim(db, 1), claim(db, 1)]);

		expect(batch1).toHaveLength(1);
		expect(batch2).toHaveLength(1);
		expect(batch1[0].op_id).not.toBe(batch2[0].op_id);
	});

	it('returns at most `limit` ops, in seq order, leaving the rest for the next claim', async () => {
		for (let i = 0; i < 5; i += 1) {
			await enqueue(db, { entity_id: `entry-${i}`, action: 'update', payload: {} });
		}

		const firstBatch = await claim(db, 3);
		const secondBatch = await claim(db, 3);

		expect(firstBatch.map((op) => op.entity_id)).toEqual(['entry-0', 'entry-1', 'entry-2']);
		expect(secondBatch.map((op) => op.entity_id)).toEqual(['entry-3', 'entry-4']);
	});

	it('returns an empty batch when limit is 0', async () => {
		await enqueue(db, { entity_id: 'entry-a', action: 'update', payload: {} });

		expect(await claim(db, 0)).toEqual([]);
	});

	it('returns an empty batch from an empty outbox', async () => {
		expect(await claim(db)).toEqual([]);
	});

	it('hands out an op again once its claim has gone stale', async () => {
		// The device died mid-push: nothing ever called ack or recordFailure, so the claim
		// was never released. Only the timeout gets this write moving again.
		const op = await enqueue(db, { entity_id: 'entry-a', action: 'update', payload: {} });
		await claim(db);
		await db.outbox.update(op.seq as number, { claimed_at: Date.now() - CLAIM_TIMEOUT_MS - 1 });

		const reclaimed = await claim(db);

		expect(reclaimed.map((o) => o.op_id)).toEqual([op.op_id]);
	});

	it('hands out an op whose claim was made by a page that no longer exists', async () => {
		// The claim is fresh in wall-clock terms, but the runtime that made it is gone: a hard
		// navigation tore the document down mid-push, so neither `ack` nor `recordFailure` ever
		// ran. Nothing is in flight any more, so the new page must be free to push it now —
		// waiting out CLAIM_TIMEOUT_MS strands a memory the app already told the elder was sent
		// (docs/BACKLOG.md #19).
		const op = await enqueue(db, { entity_id: 'entry-a', action: 'publish', payload: {} });
		await claim(db);
		await db.outbox.update(op.seq as number, { claimed_by: 'a-page-that-is-gone' });

		const reclaimed = await claim(db);

		expect(reclaimed.map((o) => o.op_id)).toEqual([op.op_id]);
	});

	it('hands out a claim stamped before claimed_by existed, treating undefined as no runtime match', async () => {
		// A row written before this fix has `claimed_at` set and no `claimed_by` field at all --
		// it never went through `claim()`'s `bulkPut`, which is the only place that stamps it.
		// `undefined !== RUNTIME_ID` must reclaim it immediately, exactly like a page that is
		// gone, rather than stranding it for the rest of CLAIM_TIMEOUT_MS (docs/BACKLOG.md #19).
		const op = await enqueue(db, { entity_id: 'entry-a', action: 'update', payload: {} });
		await db.outbox.update(op.seq as number, { claimed_at: Date.now() });

		const reclaimed = await claim(db);

		expect(reclaimed.map((o) => o.op_id)).toEqual([op.op_id]);
	});

	it('reclaims a dead-runtime claim under its original op_id, base_rev and payload', async () => {
		// The mirror image of "reclaims a stale op..." above, but for the RUNTIME_ID path rather
		// than the timeout path: a reclaimed row must carry forward the exact same op_id,
		// base_rev, and payload so a push that did land still settles as `duplicate` rather than
		// a second write. The existing page-that-is-gone test only checks op_id.
		const op = await enqueue(db, {
			entity_id: 'entry-a',
			action: 'update',
			payload: { body: 'one' },
			base_rev: 4
		});
		await claim(db);
		await db.outbox.update(op.seq as number, { claimed_by: 'a-page-that-is-gone' });

		const [reclaimed] = await claim(db);

		expect(reclaimed.op_id).toBe(op.op_id);
		expect(reclaimed.base_rev).toBe(4);
		expect(reclaimed.payload).toEqual({ body: 'one' });
	});

	it('keeps a claim that is still within its timeout', async () => {
		const op = await enqueue(db, { entity_id: 'entry-a', action: 'update', payload: {} });
		await claim(db);
		await db.outbox.update(op.seq as number, { claimed_at: Date.now() - CLAIM_TIMEOUT_MS + 5_000 });

		expect(await claim(db)).toEqual([]);
	});

	it('reclaims a stale op under its original op_id, so a landed push settles as a duplicate', async () => {
		const op = await enqueue(db, {
			entity_id: 'entry-a',
			action: 'update',
			payload: { body: 'one' },
			base_rev: 4
		});
		await claim(db);
		await db.outbox.update(op.seq as number, { claimed_at: Date.now() - CLAIM_TIMEOUT_MS - 1 });

		const [reclaimed] = await claim(db);

		expect(reclaimed.op_id).toBe(op.op_id);
		expect(reclaimed.base_rev).toBe(4);
	});
});

describe('ack', () => {
	it('removes settled ops', async () => {
		const a = await enqueue(db, { entity_id: 'entry-a', action: 'update', payload: {} });
		const b = await enqueue(db, { entity_id: 'entry-b', action: 'update', payload: {} });
		const c = await enqueue(db, { entity_id: 'entry-c', action: 'update', payload: {} });

		await ack(db, [a.op_id, c.op_id]);

		const ops = await claim(db);
		expect(ops.map((op) => op.op_id)).toEqual([b.op_id]);
	});

	it('is a no-op for an unknown op_id', async () => {
		await enqueue(db, { entity_id: 'entry-a', action: 'update', payload: {} });

		await ack(db, ['nope']);

		expect(await pendingCount(db)).toBe(1);
	});

	it('is idempotent when the same ids are acked twice', async () => {
		await enqueue(db, { entity_id: 'entry-a', action: 'update', payload: {} });
		const ops = await claim(db);
		const opIds = ops.map((op) => op.op_id);

		await ack(db, opIds);
		await ack(db, opIds);

		expect(await pendingCount(db)).toBe(0);
	});
});

describe('recordFailure', () => {
	it('increments attempts and keeps the op queued', async () => {
		const op = await enqueue(db, { entity_id: 'entry-a', action: 'update', payload: {} });

		await recordFailure(db, [op.op_id]);
		await recordFailure(db, [op.op_id]);

		const ops = await claim(db);
		expect(ops).toHaveLength(1);
		expect(ops[0].attempts).toBe(2);
	});

	it('releases the claim so the op can be claimed again', async () => {
		const op = await enqueue(db, { entity_id: 'entry-a', action: 'update', payload: {} });
		await claim(db);

		await recordFailure(db, [op.op_id]);
		const reclaimed = await claim(db);

		expect(reclaimed.map((o) => o.op_id)).toEqual([op.op_id]);
		expect(reclaimed[0].attempts).toBe(1);
	});

	it('unclaiming a failed op lets a later enqueue coalesce into it again', async () => {
		const op = await enqueue(db, {
			entity_id: 'entry-a',
			action: 'update',
			payload: { body: 'one' }
		});
		await claim(db);
		await recordFailure(db, [op.op_id]);

		await enqueue(db, { entity_id: 'entry-a', action: 'update', payload: { body: 'two' } });

		expect(await pendingCount(db)).toBe(1);
		const [merged] = await claim(db);
		expect(merged.op_id).toBe(op.op_id);
		expect(merged.payload).toEqual({ body: 'two' });
	});

	it('is a no-op for an op_id that no longer exists', async () => {
		const op = await enqueue(db, { entity_id: 'entry-a', action: 'update', payload: {} });

		await expect(recordFailure(db, [op.op_id, 'nope'])).resolves.toBeUndefined();

		const ops = await claim(db);
		expect(ops).toHaveLength(1);
		expect(ops[0].attempts).toBe(1);
	});
});

describe('isPending', () => {
	it('is true only for entries with queued ops', async () => {
		await enqueue(db, { entity_id: 'entry-a', action: 'update', payload: {} });

		expect(await isPending(db, 'entry-a')).toBe(true);
		expect(await isPending(db, 'entry-b')).toBe(false);
	});
});

describe('pendingEntityIds', () => {
	it('returns only ids with a queued op, including claimed ones', async () => {
		await enqueue(db, { entity_id: 'a', action: 'update', payload: {} });
		await claim(db);

		expect(await pendingEntityIds(db, ['a', 'b'])).toEqual(new Set(['a']));
	});
});

/**
 * A device changing hands must not push one person's queued write under another person's
 * session -- the server's journaler-only guard rejects it, and the engine's reject-and-drop
 * handling then deletes it for good (CLAUDE.md: "a local unsynced draft must never be silently
 * lost"). `session.test.ts` covers the full handoff via `adoptIdentity`; these test `enqueue`
 * and `claim` in isolation.
 */
describe('person scoping', () => {
	function auth(personId: string): CachedAuth {
		return {
			status: { setup_complete: true, signed_in: true },
			person_id: personId,
			journal_id: 'journal-1',
			is_steward: false,
			display_name: 'Someone',
			has_grants: false,
			default_surface: null
		};
	}

	it('stamps a new op with the signed-in person', async () => {
		await rememberAuth(db, auth('person-1'));

		const op = await enqueue(db, { entity_id: 'entry-a', action: 'update', payload: {} });

		expect(op.person_id).toBe('person-1');
	});

	it('stamps null when no session is remembered', async () => {
		const op = await enqueue(db, { entity_id: 'entry-a', action: 'update', payload: {} });

		expect(op.person_id).toBeNull();
	});

	it('never overwrites person_id when a later edit coalesces into an existing row', async () => {
		await rememberAuth(db, auth('person-1'));
		const first = await enqueue(db, {
			entity_id: 'entry-a',
			action: 'update',
			payload: { body: 'one' }
		});

		await rememberAuth(db, auth('person-2'));
		const coalesced = await enqueue(db, {
			entity_id: 'entry-a',
			action: 'update',
			payload: { body: 'two' }
		});

		expect(coalesced.op_id).toBe(first.op_id);
		expect(coalesced.person_id).toBe('person-1');
	});

	it('claim only offers the signed-in person’s ops, leaving another person’s queued write untouched', async () => {
		await rememberAuth(db, auth('person-1'));
		const theirs = await enqueue(db, { entity_id: 'entry-a', action: 'update', payload: {} });

		await rememberAuth(db, auth('person-2'));
		const mine = await enqueue(db, { entity_id: 'entry-b', action: 'update', payload: {} });

		const claimed = await claim(db);

		expect(claimed.map((op) => op.op_id)).toEqual([mine.op_id]);
		expect(await pendingCount(db)).toBe(2);
		expect(theirs.op_id).not.toBe(mine.op_id);
	});

	it('claim does not hand a null-owned op (queued before any session existed) to a signed-in person', async () => {
		await enqueue(db, { entity_id: 'entry-a', action: 'update', payload: {} });
		await rememberAuth(db, auth('person-1'));

		expect(await claim(db)).toEqual([]);
	});

	it('does not hand a dead-runtime claim on another person’s op to the signed-in person', async () => {
		// isClaimHeld returning false for a dead runtime must not bypass the person_id filter --
		// a claim abandoned by a torn-down page on someone else's op is still someone else's op.
		await rememberAuth(db, auth('person-2'));
		const theirs = await enqueue(db, { entity_id: 'entry-a', action: 'update', payload: {} });
		await db.outbox.update(theirs.seq as number, {
			claimed_at: Date.now(),
			claimed_by: 'a-page-that-is-gone'
		});

		await rememberAuth(db, auth('person-1'));

		expect(await claim(db)).toEqual([]);
		expect(await pendingCount(db)).toBe(1);
	});

	it('a null-owned op becomes permanently unclaimable once the device is always signed in afterward', async () => {
		// The one gap in "null never matches a signed-in person, and only matches another
		// null session": once a real session is remembered, `readAuth` never naturally
		// returns null again on this device (short of a full sign-out), so nothing can ever
		// again present the null session a null-owned op requires to be reclaimed. Whether
		// the op got stamped null here (no session yet) or by the version(5) upgrade
		// (`db.test.ts`) makes no difference -- either way it sits in the outbox forever,
		// counted by `pendingCount` but never surfaced as "stuck" to anything that reads it.
		const stuck = await enqueue(db, { entity_id: 'entry-a', action: 'update', payload: {} });
		expect(stuck.person_id).toBeNull();

		await rememberAuth(db, auth('person-1'));
		expect(await claim(db)).toEqual([]);

		// Even a later sign-out and back in as the *same* person never helps: nothing in this
		// app's flows calls `rememberAuth` with a null session once one has been remembered,
		// so readAuth's answer only ever moves between real person ids from here on.
		await rememberAuth(db, auth('person-1'));
		expect(await claim(db)).toEqual([]);
		expect(await pendingCount(db)).toBe(1);
	});
});
