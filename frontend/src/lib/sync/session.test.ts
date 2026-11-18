import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { CURSOR_KEY, type EvertoldDb } from '#lib/sync/db.ts';
import { putEntry, readCursor, readResolvedConflicts } from '#lib/sync/mirror.ts';
import { claim } from '#lib/sync/outbox.ts';
import {
	adoptIdentity,
	forgetAuth,
	readAuth,
	rememberAuth,
	type CachedAuth
} from '#lib/sync/session.ts';
import { freshDb, makeEntry } from '#lib/sync/test-helpers.ts';
import { markSeen, readSeenRev } from '#lib/viewer/readState.ts';

const AUTH: CachedAuth = {
	status: { setup_complete: true, signed_in: true },
	person_id: 'person-1',
	journal_id: 'journal-1',
	is_steward: false,
	display_name: 'Marjorie',
	has_grants: false,
	default_surface: null
};

describe('persisted session', () => {
	let db: EvertoldDb;

	beforeEach(() => {
		db = freshDb();
	});

	afterEach(async () => {
		await db.delete();
	});

	it('readAuth returns what rememberAuth stored', async () => {
		await rememberAuth(db, AUTH);

		expect(await readAuth(db)).toEqual(AUTH);
	});

	it('readAuth is null before anything is remembered', async () => {
		expect(await readAuth(db)).toBeNull();
	});

	it('defaults has_grants on a session remembered before the field existed', async () => {
		// A real device carries a row written by an earlier build. Reading it must yield a
		// usable session rather than an `undefined` that decides a landing route by accident.
		const legacy = { ...AUTH } as Partial<CachedAuth>;
		delete legacy.has_grants;
		await db.meta.put({ key: 'auth', value: legacy });

		expect(await readAuth(db)).toEqual({ ...AUTH, has_grants: false });
	});

	it('defaults default_surface on a session remembered before the field existed, not to undefined', async () => {
		const legacy = { ...AUTH } as Partial<CachedAuth>;
		delete legacy.default_surface;
		await db.meta.put({ key: 'auth', value: legacy });

		expect(await readAuth(db)).toEqual({ ...AUTH, default_surface: null });
	});

	it('forgetAuth clears it', async () => {
		await rememberAuth(db, AUTH);

		await forgetAuth(db);

		expect(await readAuth(db)).toBeNull();
	});
});

/**
 * The device changing hands.
 *
 * IndexedDB belongs to the browser profile and every row in it belongs to a person, so these
 * assert the one rule that reconciles them: when the person changes, nothing the last one left
 * behind may survive. Both halves matter and they fail in opposite directions — a cursor that
 * survives withholds memories the new person is entitled to, and rows that survive show them
 * memories they were never granted.
 */
describe('adoptIdentity', () => {
	let db: EvertoldDb;

	beforeEach(async () => {
		db = freshDb();
		await rememberAuth(db, AUTH);
	});

	afterEach(async () => {
		await db.delete();
	});

	it('drops the previous person’s cursor, so the next pull starts from nothing', async () => {
		await db.meta.put({ key: CURSOR_KEY, value: 51 });

		expect(await adoptIdentity(db, 'person-2')).toBe(true);

		expect(await readCursor(db)).toBe(0);
	});

	it('drops the previous person’s mirrored rows', async () => {
		await putEntry(db, makeEntry({ id: 'hers', visibility: 'private' }));

		await adoptIdentity(db, 'person-2');

		expect(await db.entries.count()).toBe(0);
	});

	it('clears every meta key, not a list of the ones we thought of', async () => {
		// Read state and conflict decisions both survive `wipeMirror` on purpose — they describe
		// this device, and a re-pull must not re-announce three months of writing as new. Neither
		// reasoning survives the device belonging to somebody else, and a key added later must be
		// covered without anybody remembering to add it here.
		await markSeen(db, 51);
		await db.meta.put({ key: 'a_key_invented_after_this_was_written', value: 'stale' });

		await adoptIdentity(db, 'person-2');

		expect(await readSeenRev(db)).toBe(0);
		expect(await readResolvedConflicts(db)).toEqual(new Set());
		expect(await db.meta.get('a_key_invented_after_this_was_written')).toBeUndefined();
	});

	it('leaves the outbox alone — those writes the server has never seen', async () => {
		await db.outbox.put({
			op_id: 'op-1',
			entity: 'entry',
			entity_id: 'entry-1',
			action: 'update',
			payload: { body: 'Written on a train with no signal.' },
			base_rev: null,
			attempts: 0,
			person_id: AUTH.person_id
		});

		await adoptIdentity(db, 'person-2');

		expect(await db.outbox.count()).toBe(1);
	});

	it('a queued write left behind on handoff never gets pushed under the next person, and is still there when the first person returns', async () => {
		// CLAUDE.md: "A local unsynced draft must never be silently lost." Before person_id
		// scoping, claim() offered this row to the network under person-2's session, the
		// server's journaler-only guard rejected it as not theirs, and the engine's
		// reject-and-drop handling deleted it for good.
		await db.outbox.put({
			op_id: 'op-1',
			entity: 'entry',
			entity_id: 'entry-1',
			action: 'update',
			payload: { body: 'Written on a train with no signal.' },
			base_rev: null,
			attempts: 0,
			person_id: AUTH.person_id
		});

		await adoptIdentity(db, 'person-2');
		await rememberAuth(db, { ...AUTH, person_id: 'person-2' });
		expect(await claim(db)).toEqual([]);

		await rememberAuth(db, AUTH);
		const reclaimed = await claim(db);
		expect(reclaimed.map((op) => op.op_id)).toEqual(['op-1']);
	});

	it('keeps the mirror when the same person signs in again', async () => {
		// Every ordinary boot takes this path. Wiping here would re-pull the whole journal on
		// each launch, which on a phone is the difference between instant and a spinner.
		await db.meta.put({ key: CURSOR_KEY, value: 51 });
		await putEntry(db, makeEntry({ id: 'mine' }));

		expect(await adoptIdentity(db, AUTH.person_id)).toBe(false);

		expect(await readCursor(db)).toBe(51);
		expect(await db.entries.count()).toBe(1);
	});

	it('keeps the mirror when no session was ever remembered', async () => {
		// A first sign-in on a clean device, and the boot path that just wiped after a 401. There
		// is nothing stale to inherit, and the entries present are the ones just pulled.
		await forgetAuth(db);
		await putEntry(db, makeEntry({ id: 'mine' }));

		expect(await adoptIdentity(db, 'person-2')).toBe(false);

		expect(await db.entries.count()).toBe(1);
	});
});
