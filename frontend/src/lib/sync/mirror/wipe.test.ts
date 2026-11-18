import { describe, expect, it } from 'vitest';
import type { EvertoldDb } from '#lib/sync/db.ts';
import { applyPull, readCursor, wipeMirror } from '#lib/sync/mirror.ts';
import { enqueue, pendingCount } from '#lib/sync/outbox.ts';
import { makeEntry, makeFact, makePrompt, makeReaction } from '#lib/sync/test-helpers.ts';
import { page, withFreshDb } from './helpers';

let db: EvertoldDb;
withFreshDb((fresh) => (db = fresh));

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
