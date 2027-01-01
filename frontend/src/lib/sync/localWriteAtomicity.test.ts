import Dexie, { type Table } from 'dexie';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { db } from '#lib/sync/db.ts';
import {
	createEntry,
	patchEntry,
	publishEntry,
	restoreEntry,
	setVisibility,
	trashEntry
} from '#lib/sync/entries.ts';
import { confirmFact, restoreFact, saveFact, trashFact } from '#lib/sync/facts.ts';
import { putEntry, putFact, putPrompt, putReaction } from '#lib/sync/mirror.ts';
import { enqueue, pendingEntityIds } from '#lib/sync/outbox.ts';
import {
	askQuestion,
	composePrompt,
	editAsk,
	getPrompt,
	reorderPrompt,
	retirePrompt,
	setAskWithdrawn,
	skipPrompt,
	snoozePrompt
} from '#lib/sync/prompts.ts';
import { toggleReaction } from '#lib/sync/reactions.ts';
import { makeEntry, makeFact, makePrompt, makeReaction } from '#lib/sync/test-helpers.ts';

vi.mock('#lib/sync/engine.ts', () => ({ engine: { syncNow: vi.fn(() => Promise.resolve()) } }));
vi.mock('#lib/sync/api.ts', () => ({ syncPull: vi.fn(), syncPush: vi.fn() }));
vi.mock('#lib/sync/outbox.ts', async (importOriginal) => {
	const actual = await importOriginal<typeof import('#lib/sync/outbox.ts')>();
	return { ...actual, enqueue: vi.fn(actual.enqueue) };
});

/**
 * A server row may be written over the mirror only when its entity has no queued op. That rule
 * holds only if a local write's mirror row and its op become visible together, so each case
 * here lets the engine's guarded write start at the worst moment: after the mirror row is
 * written, just before the op is queued.
 */
describe('a local write and its op land as one', () => {
	beforeEach(async () => {
		vi.clearAllMocks();
		await Promise.all(
			[db.entries, db.facts, db.prompts, db.reactions, db.outbox, db.meta].map((table) =>
				table.clear()
			)
		);
	});

	const id = 'row-1';
	const gone = '2026-01-02T00:00:00Z';
	const ask = async () => (await getPrompt(id))!;
	const entry = (over = {}) => putEntry(db, makeEntry({ id, ...over }));
	const fact = (over = {}) => putFact(db, makeFact({ id, ...over }));
	const prompt = () => putPrompt(db, makePrompt({ id }));

	const cases: [string, Table, () => Promise<void>, () => Promise<unknown>][] = [
		['patchEntry', db.entries, entry, () => patchEntry(id, { body: 'Newer words.' })],
		['publishEntry', db.entries, entry, () => publishEntry(id)],
		['trashEntry', db.entries, entry, () => trashEntry(id)],
		['restoreEntry', db.entries, () => entry({ deleted_at: gone }), () => restoreEntry(id)],
		[
			'setVisibility',
			db.entries,
			() => entry({ visibility: 'private' }),
			() => setVisibility(id, 'custom', { person_ids: ['p-1'] })
		],
		[
			'saveFact',
			db.facts,
			fact,
			() => saveFact('journal-1', { kind: 'person', name: 'Newer name' }, id)
		],
		['trashFact', db.facts, fact, () => trashFact(id)],
		['restoreFact', db.facts, () => fact({ deleted_at: gone }), () => restoreFact(id)],
		['confirmFact', db.facts, () => fact({ status: 'suggested' }), () => confirmFact(id)],
		['skipPrompt', db.prompts, prompt, () => skipPrompt(id)],
		['snoozePrompt', db.prompts, prompt, () => snoozePrompt(id, '2027-01-01T00:00:00Z')],
		['editAsk', db.prompts, prompt, () => editAsk(id, 'Newer question?')],
		['setAskWithdrawn', db.prompts, prompt, async () => setAskWithdrawn(await ask(), true)],
		['reorderPrompt', db.prompts, prompt, () => reorderPrompt(id, 42)],
		['retirePrompt', db.prompts, prompt, () => retirePrompt(id)],
		[
			'toggleReaction',
			db.reactions,
			() => putReaction(db, makeReaction({ id, entry_id: 'e-1', person_id: 'p-1', emoji: '❤️' })),
			() => toggleReaction('e-1', 'p-1', '❤️')
		]
	];

	it.each(cases)('%s survives an older server row', async (_name, table, seed, write) => {
		await seed();
		const older = await table.get(id);
		const realEnqueue = vi.mocked(enqueue).getMockImplementation()!;
		let engineWrite: PromiseLike<void> | undefined;
		vi.mocked(enqueue).mockImplementationOnce((target, input) => {
			// Not awaited: inside one transaction it can only run after that transaction commits.
			engineWrite = Dexie.ignoreTransaction(() =>
				db.transaction('rw', [table, db.outbox], async () => {
					if ((await pendingEntityIds(db, [id])).has(id)) return;
					await table.put(older);
				})
			);
			return realEnqueue(target, input);
		});

		// `is_deleted` is derived on store; the returned object may still carry the old one.
		const written = { ...((await write()) as Record<string, unknown>) };
		delete written.is_deleted;
		expect(engineWrite).toBeDefined();
		await engineWrite;

		expect(await table.get(id)).toMatchObject(written);
		expect(await table.get(id)).not.toEqual(older);
	});

	it('leaves the mirror untouched when the op cannot be queued', async () => {
		await entry({ body: 'Original.' });
		vi.mocked(enqueue).mockRejectedValueOnce(new Error('no space'));

		await expect(patchEntry(id, { body: 'Never queued.' })).rejects.toThrow('no space');

		expect((await db.entries.get(id))?.body).toBe('Original.');
	});

	const creates: [string, Table, () => Promise<unknown>][] = [
		['createEntry', db.entries, () => createEntry('journal-1', { body: 'Never queued.' })],
		['composePrompt', db.prompts, () => composePrompt('journal-1', 'Never queued?')],
		['askQuestion', db.prompts, () => askQuestion('journal-1', 'p-1', 'Never queued?')]
	];

	it.each(creates)('%s leaves no orphan row when the op cannot be queued', async (...row) => {
		const [, table, create] = row;
		vi.mocked(enqueue).mockRejectedValueOnce(new Error('no space'));

		await expect(create()).rejects.toThrow('no space');

		expect(await table.count()).toBe(0);
	});

	it('keeps call order for writes made while the database is still opening', async () => {
		await entry({ body: 'Original.' });
		db.close({ disableAutoOpen: false });

		await Promise.all([patchEntry(id, { body: 'Last words.' }), publishEntry(id)]);

		expect((await db.outbox.orderBy('seq').toArray()).map((op) => op.action)).toEqual([
			'update',
			'publish'
		]);
		expect(await db.entries.get(id)).toMatchObject({ body: 'Last words.' });
	});
});
