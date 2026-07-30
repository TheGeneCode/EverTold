import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import type { EvertoldDb } from '$lib/sync/db';
import { forgetAuth, readAuth, rememberAuth, type CachedAuth } from '$lib/sync/session';
import { freshDb } from '$lib/sync/test-helpers';

const AUTH: CachedAuth = {
	status: { setup_complete: true, signed_in: true },
	person_id: 'person-1',
	journal_id: 'journal-1',
	is_steward: false,
	display_name: 'Marjorie'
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

	it('forgetAuth clears it', async () => {
		await rememberAuth(db, AUTH);

		await forgetAuth(db);

		expect(await readAuth(db)).toBeNull();
	});
});
