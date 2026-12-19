import Dexie from 'dexie';
import { afterEach, describe, expect, it } from 'vitest';
import { db, EvertoldDb } from '#lib/sync/db.ts';
import { makePrompt } from '#lib/sync/test-helpers.ts';

/**
 * The version(5) upgrade that backstops person-scoping (`outbox.test.ts`, `session.test.ts`)
 * for outbox rows a device already queued before this field existed.
 */
describe('EvertoldDb version(5) upgrade', () => {
	const names: string[] = [];

	afterEach(async () => {
		while (names.length > 0) await Dexie.delete(names.pop() as string);
	});

	function legacyV4(name: string): Dexie {
		const legacy = new Dexie(name);
		legacy.version(1).stores({
			entries: 'id, journal_id, is_deleted, is_conflict, conflict_of_entry_id, created_at',
			outbox: '++seq, &op_id, [entity+entity_id+action], entity_id',
			meta: 'key'
		});
		legacy.version(2).stores({
			prompts: 'id, journal_id, state, is_deleted, offered_at, position'
		});
		legacy.version(3).stores({
			facts: 'id, journal_id, role, relation, status, is_deleted'
		});
		legacy.version(4).stores({
			journals: 'id, journaler_person_id',
			prompts: 'id, journal_id, state, is_deleted, offered_at, position, author_person_id'
		});
		return legacy;
	}

	it('stamps a pre-existing outbox row with the remembered session’s person', async () => {
		const name = `upgrade-v5-${Date.now()}-${Math.random().toString(36).slice(2)}`;
		names.push(name);
		const legacy = legacyV4(name);
		await legacy.open();
		await legacy.table('meta').put({ key: 'auth', value: { person_id: 'person-1' } });
		await legacy.table('outbox').put({
			op_id: 'op-1',
			entity: 'entry',
			entity_id: 'entry-1',
			action: 'update',
			payload: { body: 'Written before this device knew about person_id.' },
			base_rev: null,
			attempts: 0
		});
		legacy.close();

		const upgraded = new EvertoldDb(name);
		try {
			await upgraded.open();
			expect(upgraded.verno).toBe(11);
			const row = await upgraded.outbox.get(1);
			expect(row?.person_id).toBe('person-1');
		} finally {
			upgraded.close();
		}
	});

	it('stamps null when no session was ever remembered on that device', async () => {
		const name = `upgrade-v5-no-auth-${Date.now()}-${Math.random().toString(36).slice(2)}`;
		names.push(name);
		const legacy = legacyV4(name);
		await legacy.open();
		await legacy.table('outbox').put({
			op_id: 'op-1',
			entity: 'entry',
			entity_id: 'entry-1',
			action: 'update',
			payload: {},
			base_rev: null,
			attempts: 0
		});
		legacy.close();

		const upgraded = new EvertoldDb(name);
		try {
			await upgraded.open();
			const row = await upgraded.outbox.get(1);
			expect(row?.person_id).toBeNull();
		} finally {
			upgraded.close();
		}
	});

	it('stamps every row of a large pre-existing outbox without dropping or truncating any', async () => {
		// A device that has been offline a long time -- or one whose sync engine has been
		// stuck failing -- can carry a deep queue. The `.toCollection().modify()` call in
		// the version(5) upgrade runs inside one IndexedDB transaction; this guards against a
		// per-row failure or a silent partial write on a batch far bigger than any other test
		// here exercises.
		const name = `upgrade-v5-large-${Date.now()}-${Math.random().toString(36).slice(2)}`;
		names.push(name);
		const legacy = legacyV4(name);
		await legacy.open();
		await legacy.table('meta').put({ key: 'auth', value: { person_id: 'person-1' } });
		const ROW_COUNT = 500;
		await legacy.table('outbox').bulkPut(
			Array.from({ length: ROW_COUNT }, (_, i) => ({
				op_id: `op-${i}`,
				entity: 'entry',
				entity_id: `entry-${i}`,
				action: 'update',
				payload: { body: `row ${i}` },
				base_rev: null,
				attempts: 0
			}))
		);
		legacy.close();

		const upgraded = new EvertoldDb(name);
		try {
			await upgraded.open();
			expect(await upgraded.outbox.count()).toBe(ROW_COUNT);
			const rows = await upgraded.outbox.toArray();
			expect(rows.every((row) => row.person_id === 'person-1')).toBe(true);
			// Payloads survive the upgrade untouched -- `.modify()` patches only `person_id`.
			const sample = rows.find((row) => row.op_id === 'op-250');
			expect(sample?.payload).toEqual({ body: 'row 250' });
		} finally {
			upgraded.close();
		}
	});

	it('the version(7) compound visibility indexes are real and queryable', async () => {
		// Handoff risk area #1: nothing in phase 2 queries `[journal_id+visibility]` or
		// `[about_entry_id+visibility]` yet -- they're forward-looking for phase 5's readers.
		// A typo in the schema string (a wrong bracket, a misspelled key path) would not
		// throw on `.open()` and would sit silent until phase 5 tried to use it and got a
		// Dexie "index not found" at runtime. Querying both compound indexes here, against
		// the app's own `db` instance rather than a hand-rolled legacy schema, pins that the
		// index actually exists and actually filters -- not just that `verno` reached 7.
		await db.prompts.clear();
		await db.prompts.bulkPut([
			{
				...makePrompt({ id: 'pub-in-j1', journal_id: 'j1', visibility: 'public' }),
				is_deleted: 0
			},
			{
				...makePrompt({ id: 'priv-in-j1', journal_id: 'j1', visibility: 'private' }),
				is_deleted: 0
			},
			{
				...makePrompt({ id: 'pub-in-j2', journal_id: 'j2', visibility: 'public' }),
				is_deleted: 0
			},
			{
				...makePrompt({
					id: 'pub-about-e1',
					journal_id: 'j1',
					about_entry_id: 'e1',
					visibility: 'public'
				}),
				is_deleted: 0
			},
			{
				...makePrompt({
					id: 'priv-about-e1',
					journal_id: 'j1',
					about_entry_id: 'e1',
					visibility: 'private'
				}),
				is_deleted: 0
			}
		]);

		const publicInJ1 = await db.prompts
			.where('[journal_id+visibility]')
			.equals(['j1', 'public'])
			.toArray();
		expect(publicInJ1.map((row) => row.id).sort()).toEqual(['pub-about-e1', 'pub-in-j1']);

		const publicAboutE1 = await db.prompts
			.where('[about_entry_id+visibility]')
			.equals(['e1', 'public'])
			.toArray();
		expect(publicAboutE1.map((row) => row.id)).toEqual(['pub-about-e1']);

		await db.prompts.clear();
	});

	it('opens a fresh v1 database (pre-outbox-scoping) straight up to v5', async () => {
		const name = `upgrade-v5-fresh-${Date.now()}-${Math.random().toString(36).slice(2)}`;
		names.push(name);
		const legacy = new Dexie(name);
		legacy.version(1).stores({
			entries: 'id, journal_id, is_deleted, is_conflict, conflict_of_entry_id, created_at',
			outbox: '++seq, &op_id, [entity+entity_id+action], entity_id',
			meta: 'key'
		});
		await legacy.open();
		legacy.close();

		const upgraded = new EvertoldDb(name);
		try {
			await upgraded.open();
			expect(upgraded.verno).toBe(11);
			expect(await upgraded.outbox.count()).toBe(0);
		} finally {
			upgraded.close();
		}
	});
});

/**
 * The additive store `mirror.ts::applyPull` parks unacked pulls into.
 * No upgrade function to test -- same reasoning as the version(2)-(4) precedents above -- just
 * that the store exists and is queryable.
 */
describe('EvertoldDb version(8) deferredPulls', () => {
	it('opens with a queryable deferredPulls store', async () => {
		const name = `version-8-${Date.now()}-${Math.random().toString(36).slice(2)}`;
		const opened = new EvertoldDb(name);
		try {
			await opened.open();
			expect(opened.verno).toBe(11);
			await opened.deferredPulls.put({
				key: 'entry:x',
				entity: 'entry',
				entity_id: 'x',
				kind: 'tombstone'
			});

			const row = await opened.deferredPulls.where('entity_id').equals('x').first();
			expect(row?.key).toBe('entry:x');
		} finally {
			opened.close();
			await Dexie.delete(name);
		}
	});
});

describe('EvertoldDb version(11) upgrade', () => {
	it('version(11) upgrade resets the sync cursor to 0', async () => {
		const name = `upgrade-v11-${Date.now()}-${Math.random().toString(36).slice(2)}`;
		const legacy = new Dexie(name);
		legacy.version(1).stores({
			entries: 'id, journal_id, is_deleted, is_conflict, conflict_of_entry_id, created_at',
			outbox: '++seq, &op_id, [entity+entity_id+action], entity_id',
			meta: 'key'
		});
		await legacy.open();
		await legacy.table('meta').put({ key: 'cursor', value: 42 });
		legacy.close();

		const upgraded = new EvertoldDb(name);
		try {
			await upgraded.open();
			expect((await upgraded.meta.get('cursor'))?.value).toBe(0);
		} finally {
			upgraded.close();
			await Dexie.delete(name);
		}
	});
});

/** The additive store `uploads.ts` queues recordings into. No upgrade function to test. */
describe('EvertoldDb version(10) pendingUploads', () => {
	it('opens with a queryable pendingUploads store', async () => {
		const name = `version-10-${Date.now()}-${Math.random().toString(36).slice(2)}`;
		const opened = new EvertoldDb(name);
		try {
			await opened.open();
			await opened.pendingUploads.put({
				id: 'a-1',
				entry_id: 'e-1',
				person_id: 'p-1',
				blob: new Blob([new Uint8Array([1])]),
				mime: 'audio/webm',
				filename: 'recording-2026-12-09.webm',
				duration_ms: 1,
				created_at: '2026-12-09T00:00:00.000Z',
				state: 'queued',
				attempts: 0,
				last_status: null
			});

			const row = await opened.pendingUploads.where('entry_id').equals('e-1').first();
			expect(row?.id).toBe('a-1');
		} finally {
			opened.close();
			await Dexie.delete(name);
		}
	});
});
