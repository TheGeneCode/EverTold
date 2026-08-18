import Dexie from 'dexie';
import { afterEach, describe, expect, it } from 'vitest';
import { EvertoldDb } from '$lib/sync/db';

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
			expect(upgraded.verno).toBe(6);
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
			expect(upgraded.verno).toBe(6);
			expect(await upgraded.outbox.count()).toBe(0);
		} finally {
			upgraded.close();
		}
	});
});
