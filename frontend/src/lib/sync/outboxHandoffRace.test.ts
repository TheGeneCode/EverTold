import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import type { EvertoldDb } from '#lib/sync/db.ts';
import { claim, enqueue } from '#lib/sync/outbox.ts';
import { adoptIdentity, rememberAuth, type CachedAuth } from '#lib/sync/session.ts';
import { freshDb } from '#lib/sync/test-helpers.ts';

/**
 * `enqueue()` and `claim()` used to read the current session with an un-transacted
 * `readAuth(db)` call *before* opening their own `db.outbox` transaction, leaving a window
 * where a concurrent `adoptIdentity` (a same-device handoff) could complete in between,
 * stamping or matching a row against a session that had already signed out.
 *
 * Both now read `meta` from inside a transaction widened to cover `outbox` and `meta`
 * together, the same tables `adoptIdentity` itself transacts over — so IndexedDB serializes
 * the two against each other and the window is gone: a genuinely concurrent `enqueue()` (or
 * `claim()`) and `adoptIdentity()` always resolve as if one had run entirely before the other,
 * never interleaved.
 */
function authFor(personId: string): CachedAuth {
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

let db: EvertoldDb;

beforeEach(() => {
	db = freshDb();
});

afterEach(async () => {
	await db.delete();
});

describe('enqueue racing a concurrent handoff', () => {
	it('stamps an op for exactly one of the two sessions, never a value neither one ever held', async () => {
		await rememberAuth(db, authFor('person-a'));

		const [op] = await Promise.all([
			enqueue(db, { entity_id: 'entry-a', action: 'update', payload: {} }),
			(async () => {
				await adoptIdentity(db, 'person-b');
				await rememberAuth(db, authFor('person-b'));
			})()
		]);

		expect(['person-a', 'person-b']).toContain(op.person_id);
	});

	it('an op stamped for the pre-handoff person is still reachable once that person signs back in', async () => {
		// Whichever side of the race `enqueue` landed on, the op must never become orphaned —
		// `claim()` has to be able to find it again under *some* real session.
		await rememberAuth(db, authFor('person-a'));

		const [op] = await Promise.all([
			enqueue(db, { entity_id: 'entry-a', action: 'update', payload: {} }),
			(async () => {
				await adoptIdentity(db, 'person-b');
				await rememberAuth(db, authFor('person-b'));
			})()
		]);

		await rememberAuth(db, authFor(op.person_id as string));
		const claimed = await claim(db);
		expect(claimed.map((claimedOp) => claimedOp.op_id)).toEqual([op.op_id]);
	});
});

describe('claim racing a concurrent handoff', () => {
	it('resolves cleanly to either the op or nothing -- never a corrupted or duplicated result', async () => {
		// `Promise.all` only proves both calls finish; it can't observe which transaction's
		// commit actually won the race, so this can't assert *which* branch happened -- only
		// that whichever one did, `claim()`'s result stayed well-formed rather than racing its
		// own read against its own write.
		await rememberAuth(db, authFor('person-a'));
		const queued = await enqueue(db, { entity_id: 'entry-a', action: 'update', payload: {} });
		expect(queued.person_id).toBe('person-a');

		const [claimed] = await Promise.all([
			claim(db),
			(async () => {
				await adoptIdentity(db, 'person-b');
				await rememberAuth(db, authFor('person-b'));
			})()
		]);

		expect(claimed.length).toBeLessThanOrEqual(1);
		if (claimed.length === 1) expect(claimed[0].op_id).toBe(queued.op_id);
	});
});
