import Dexie from 'dexie';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { db, EvertoldDb } from '#lib/sync/db.ts';
import {
	listMirrorJournals,
	myAsks,
	putJournals,
	putPrompt,
	wipeMirror
} from '#lib/sync/mirror.ts';
import { askQuestion, editAsk, setAskWithdrawn } from '#lib/sync/prompts.ts';
import { freshDb, makeJournal, makePrompt } from '#lib/sync/test-helpers.ts';

/**
 * A Viewer's ask is the one write that reaches the outbox from outside a journal's own
 * Journaler, so what is pinned here is the *shape* of the optimistic row: a row whose fields
 * disagree with the `PromptOut` the push ack returns would render as two questions in the
 * asker's list until the next full re-pull.
 */

// Same contract as prompts.test.ts: mirror + outbox, then *ask* the engine to sync, so these
// assertions are about the queue rather than a race with it.
vi.mock('#lib/sync/engine.ts', () => ({ engine: { syncNow: vi.fn(() => Promise.resolve()) } }));
vi.mock('#lib/sync/api.ts', () => ({ syncPull: vi.fn(), syncPush: vi.fn() }));

describe('askQuestion', () => {
	beforeEach(async () => {
		vi.clearAllMocks();
		await db.prompts.clear();
		await db.outbox.clear();
		await db.journals.clear();
	});

	it('writes an optimistic custom prompt', async () => {
		const created = await askQuestion('j1', 'p1', 'Why?');

		expect(await db.prompts.get(created.id)).toMatchObject({
			journal_id: 'j1',
			source: 'custom',
			state: 'pile',
			template_text: 'Why?',
			rendered_text: 'Why?',
			about_entry_id: null,
			author_person_id: 'p1',
			position: 0,
			rev: 0,
			is_deleted: 0
		});
	});

	it('derives followup from aboutEntryId', async () => {
		const created = await askQuestion('j1', 'p1', 'Why?', 'e1');

		expect(await db.prompts.get(created.id)).toMatchObject({
			source: 'followup',
			about_entry_id: 'e1'
		});
	});

	it('enqueues one create op carrying about_entry_id', async () => {
		const created = await askQuestion('j1', 'p1', 'Why?', 'e1');

		const ops = await db.outbox.toArray();
		expect(ops).toHaveLength(1);
		expect(ops[0]).toMatchObject({
			entity: 'prompt',
			entity_id: created.id,
			action: 'create'
		});
		expect(ops[0].payload).toEqual({
			journal_id: 'j1',
			text: 'Why?',
			about_entry_id: 'e1',
			visibility: 'public',
			telling_group_id: null
		});
	});

	it('queues telling_group_id on the payload and the mirror row', async () => {
		const created = await askQuestion('j1', 'p1', 'Why?', null, 'public', 'g1');

		const [op] = await db.outbox.toArray();
		expect(op.payload).toMatchObject({ telling_group_id: 'g1' });
		expect(await db.prompts.get(created.id)).toMatchObject({
			telling_group_id: 'g1',
			also_asked_names: null
		});
	});

	it('sends about_entry_id explicitly as null for a free-standing question', async () => {
		await askQuestion('j1', 'p1', 'Why?');

		const [op] = await db.outbox.toArray();
		expect(op.payload).toEqual({
			journal_id: 'j1',
			text: 'Why?',
			about_entry_id: null,
			visibility: 'public',
			telling_group_id: null
		});
	});

	it('does not coalesce two distinct questions', async () => {
		const first = await askQuestion('j1', 'p1', 'Why?');
		const second = await askQuestion('j1', 'p1', 'And then?');

		// `enqueue` coalesces on [entity+entity_id+action], so two rows here is the assertion
		// that each ask minted its own id rather than reusing one.
		const ops = await db.outbox.toArray();
		expect(ops).toHaveLength(2);
		expect(new Set(ops.map((op) => op.entity_id))).toEqual(new Set([first.id, second.id]));
		expect(first.id).not.toBe(second.id);
	});

	it('mirrors the chosen visibility before any sync', async () => {
		const created = await askQuestion('j1', 'p1', 'Why?', null, 'private');

		expect((await db.prompts.get(created.id))?.visibility).toBe('private');
	});

	it('enqueues the chosen visibility alongside the rest of the payload', async () => {
		await askQuestion('j1', 'p1', 'Why?', null, 'private');

		const [op] = await db.outbox.toArray();
		expect(op.payload).toEqual({
			journal_id: 'j1',
			text: 'Why?',
			about_entry_id: null,
			visibility: 'private',
			telling_group_id: null
		});
	});

	it('defaults to public when no visibility is given', async () => {
		const created = await askQuestion('j1', 'p1', 'Why?');

		expect((await db.prompts.get(created.id))?.visibility).toBe('public');
		const [op] = await db.outbox.toArray();
		expect(op.payload).toMatchObject({ visibility: 'public' });
	});
});

describe('myAsks / mirrored journals', () => {
	let testDb: EvertoldDb;

	beforeEach(() => {
		testDb = freshDb();
	});

	afterEach(async () => {
		testDb.close();
		await Dexie.delete(testDb.name);
	});

	it("returns only this person's live questions, newest first", async () => {
		await putPrompt(
			testDb,
			makePrompt({
				id: 'ruth-old',
				author_person_id: 'ruth',
				created_at: '2026-01-01T00:00:00Z'
			})
		);
		await putPrompt(
			testDb,
			makePrompt({
				id: 'ruth-new',
				author_person_id: 'ruth',
				created_at: '2026-02-01T00:00:00Z'
			})
		);
		await putPrompt(testDb, makePrompt({ id: 'eve', author_person_id: 'eve' }));
		await putPrompt(
			testDb,
			makePrompt({ id: 'ruth-template', author_person_id: 'ruth', state: 'template' })
		);
		await putPrompt(
			testDb,
			makePrompt({
				id: 'ruth-trashed',
				author_person_id: 'ruth',
				deleted_at: '2026-03-01T00:00:00Z'
			})
		);
		// A reservoir draw has no author at all; `null` must not match a person id.
		await putPrompt(testDb, makePrompt({ id: 'unauthored', author_person_id: null }));

		expect((await myAsks(testDb, 'ruth')).map((row) => row.id)).toEqual(['ruth-new', 'ruth-old']);
	});

	it('returns nothing for a person who has asked nothing', async () => {
		await putPrompt(testDb, makePrompt({ id: 'eve', author_person_id: 'eve' }));

		expect(await myAsks(testDb, 'ruth')).toEqual([]);
	});

	it('opens a version(3)-shaped database and still queries by author', async () => {
		// The upgrade is additive (a store plus one index), so it must need no upgrade function.
		// A real device carries a v3 database; an UpgradeError here would lock a Viewer out of
		// their own mirror.
		const name = `upgrade-${Date.now()}-${Math.random().toString(36).slice(2)}`;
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
		await legacy.open();
		await legacy
			.table('prompts')
			.put({ ...makePrompt({ author_person_id: 'ruth' }), is_deleted: 0 });
		legacy.close();

		const upgraded = new EvertoldDb(name);
		try {
			await upgraded.open();
			expect(upgraded.verno).toBe(12);
			expect((await myAsks(upgraded, 'ruth')).map((row) => row.id)).toEqual(['prompt-1']);
		} finally {
			upgraded.close();
			await Dexie.delete(name);
		}
	});

	it('wipeMirror clears cached journals', async () => {
		await putJournals(testDb, [makeJournal({ id: 'j1' }), makeJournal({ id: 'j2' })]);
		expect((await listMirrorJournals(testDb)).map((row) => row.id)).toEqual(['j1', 'j2']);

		await wipeMirror(testDb);

		expect(await listMirrorJournals(testDb)).toEqual([]);
	});

	it('breaks a same-millisecond created_at tie by id, exactly as the server does', async () => {
		// Two asks minted in the same millisecond — a double-tap, or two devices syncing at
		// once — must not let this list and the online `list_asks` disagree about which comes
		// first. The server orders `created_at desc, id desc`; so does `myAsks`.
		const tied = '2026-05-01T00:00:00.000Z';
		// Inserted with the *later* id first, so plain fetch order would produce the opposite
		// answer to the tiebreak and a regression could not pass by accident.
		await putPrompt(
			testDb,
			makePrompt({ id: 'zzz-later-id', author_person_id: 'ruth', created_at: tied })
		);
		await putPrompt(
			testDb,
			makePrompt({ id: 'aaa-earlier-id', author_person_id: 'ruth', created_at: tied })
		);

		const ids = (await myAsks(testDb, 'ruth')).map((row) => row.id);

		expect(ids).toEqual(['zzz-later-id', 'aaa-earlier-id']);
	});

	it('opens a version(1)-shaped database (pre-prompts) straight up to v5', async () => {
		// The earliest possible real device: no prompts/facts/journals stores ever existed.
		// Every later `version(n)` call must be additive enough that this upgrades cleanly.
		const name = `upgrade-v1-${Date.now()}-${Math.random().toString(36).slice(2)}`;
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
			expect(upgraded.verno).toBe(12);
			expect(await myAsks(upgraded, 'ruth')).toEqual([]);
			await putJournals(upgraded, [makeJournal({ id: 'j1' })]);
			expect((await listMirrorJournals(upgraded)).map((row) => row.id)).toEqual(['j1']);
		} finally {
			upgraded.close();
			await Dexie.delete(name);
		}
	});

	it('opens a version(2)-shaped database (prompts, no facts/journals) up to v5', async () => {
		const name = `upgrade-v2-${Date.now()}-${Math.random().toString(36).slice(2)}`;
		const legacy = new Dexie(name);
		legacy.version(1).stores({
			entries: 'id, journal_id, is_deleted, is_conflict, conflict_of_entry_id, created_at',
			outbox: '++seq, &op_id, [entity+entity_id+action], entity_id',
			meta: 'key'
		});
		legacy.version(2).stores({
			prompts: 'id, journal_id, state, is_deleted, offered_at, position'
		});
		await legacy.open();
		// Pre-migration rows carry no `author_person_id` at all — confirm the widened index
		// doesn't choke on a row that predates the field existing.
		await legacy.table('prompts').put({ ...makePrompt({ id: 'legacy-no-author' }), is_deleted: 0 });
		legacy.close();

		const upgraded = new EvertoldDb(name);
		try {
			await upgraded.open();
			expect(upgraded.verno).toBe(12);
			expect(await myAsks(upgraded, 'ruth')).toEqual([]);
			expect(await upgraded.prompts.get('legacy-no-author')).toBeDefined();
		} finally {
			upgraded.close();
			await Dexie.delete(name);
		}
	});

	it('re-declaring the prompts store in v4 preserves existing rows and their data', async () => {
		// The plan asserts "re-declaring `prompts` with an extra index preserves existing rows"
		// (handoff risk #5) — assert the full row survives, not just its presence.
		const name = `upgrade-preserve-${Date.now()}-${Math.random().toString(36).slice(2)}`;
		const legacy = new Dexie(name);
		legacy.version(1).stores({
			entries: 'id, journal_id, is_deleted, is_conflict, conflict_of_entry_id, created_at',
			outbox: '++seq, &op_id, [entity+entity_id+action], entity_id',
			meta: 'key'
		});
		legacy.version(2).stores({
			prompts: 'id, journal_id, state, is_deleted, offered_at, position'
		});
		await legacy.open();
		const original = {
			...makePrompt({ id: 'preserved', rendered_text: 'Keep me' }),
			is_deleted: 0
		};
		await legacy.table('prompts').put(original);
		legacy.close();

		const upgraded = new EvertoldDb(name);
		try {
			await upgraded.open();
			const row = await upgraded.prompts.get('preserved');
			expect(row).toEqual(original);
		} finally {
			upgraded.close();
			await Dexie.delete(name);
		}
	});
});

describe('askQuestion optimistic row shape', () => {
	beforeEach(async () => {
		vi.clearAllMocks();
		await db.prompts.clear();
		await db.outbox.clear();
	});

	it('carries exactly the wire Prompt fields plus the indexable is_deleted twin', async () => {
		// Guards handoff risk #6: any field present on `PromptOut` but missing/mistyped here
		// would surface as a mismatched row only after the push ack overwrites it — silently,
		// until then. `composePrompt`'s optimistic row is the known-good shape to diff against;
		// the only fields that should ever legitimately differ are the ones the two functions
		// document as intentionally different.
		const wireShapedKeys = Object.keys(makePrompt()).sort();
		const created = await askQuestion('j1', 'p1', 'Why?', 'e1');
		const createdKeys = Object.keys(created)
			.filter((key) => key !== 'is_deleted')
			.sort();

		expect(createdKeys).toEqual(wireShapedKeys);
	});
});

describe('editAsk', () => {
	beforeEach(async () => {
		vi.clearAllMocks();
		await db.prompts.clear();
		await db.outbox.clear();
	});

	it('rewords the mirror row and queues one update', async () => {
		await putPrompt(db, makePrompt({ id: 'p-1', template_text: 'Old?', rendered_text: 'Old?' }));

		await editAsk('p-1', 'New?');

		expect(await db.prompts.get('p-1')).toMatchObject({
			template_text: 'New?',
			rendered_text: 'New?'
		});
		const ops = await db.outbox.toArray();
		expect(ops).toHaveLength(1);
		expect(ops[0]).toMatchObject({
			entity: 'prompt',
			entity_id: 'p-1',
			action: 'update',
			payload: { text: 'New?' }
		});
	});

	it('two edits coalesce into one update with the newest text', async () => {
		await putPrompt(db, makePrompt({ id: 'p-1' }));

		await editAsk('p-1', 'First?');
		await editAsk('p-1', 'Second?');

		const ops = await db.outbox.toArray();
		expect(ops).toHaveLength(1);
		expect(ops[0].payload).toEqual({ text: 'Second?' });
	});
});

describe('setAskWithdrawn', () => {
	beforeEach(async () => {
		vi.clearAllMocks();
		await db.prompts.clear();
		await db.outbox.clear();
	});

	it('tombstones the row and queues withdraw', async () => {
		await putPrompt(db, makePrompt({ id: 'p-1' }));
		const current = (await db.prompts.get('p-1'))!;

		await setAskWithdrawn(current, true);

		expect((await db.prompts.get('p-1'))?.is_deleted).toBe(1);
		const ops = await db.outbox.toArray();
		expect(ops).toHaveLength(1);
		expect(ops[0]).toMatchObject({
			entity: 'prompt',
			entity_id: 'p-1',
			action: 'withdraw',
			payload: { withdrawn: true }
		});
	});

	it('remove, undo, remove ends withdrawn as exactly one op', async () => {
		await putPrompt(db, makePrompt({ id: 'p-1' }));
		let current = (await db.prompts.get('p-1'))!;

		current = await setAskWithdrawn(current, true);
		current = await setAskWithdrawn(current, false);
		await setAskWithdrawn(current, true);

		const ops = await db.outbox.toArray();
		expect(ops).toHaveLength(1);
		expect(ops[0]).toMatchObject({ action: 'withdraw', payload: { withdrawn: true } });
	});

	it('undo puts back a row the mirror no longer has', async () => {
		await putPrompt(db, makePrompt({ id: 'p-1' }));
		const snapshot = (await db.prompts.get('p-1'))!;
		await db.prompts.delete('p-1');

		const restored = await setAskWithdrawn(snapshot, false);

		expect(restored.is_deleted).toBe(0);
		expect(restored.deleted_at).toBeNull();
		expect(await db.prompts.get('p-1')).toMatchObject({ is_deleted: 0, deleted_at: null });
	});
});
