import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import type { EvertoldDb } from '$lib/sync/db';
import { forgetAuth, readAuth, rememberAuth, type CachedAuth } from '$lib/sync/session';
import { freshDb } from '$lib/sync/test-helpers';

const AUTH: CachedAuth = {
	status: { setup_complete: true, signed_in: true },
	person_id: 'person-1',
	journal_id: 'journal-1',
	is_steward: false,
	display_name: 'Marjorie',
	has_grants: false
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

	it('forgetAuth clears it', async () => {
		await rememberAuth(db, AUTH);

		await forgetAuth(db);

		expect(await readAuth(db)).toBeNull();
	});
});
