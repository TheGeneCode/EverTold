import { beforeEach, describe, expect, it, vi } from 'vitest';
import { syncPull, syncPush } from '#lib/sync/api.ts';
import { db } from '#lib/sync/db.ts';
import { putPrompt } from '#lib/sync/mirror.ts';
import {
	composePrompt,
	getOffered,
	getPrompt,
	listPile,
	markAnswered,
	reorderPrompt,
	retirePrompt,
	skipPrompt,
	snoozePrompt
} from '#lib/sync/prompts.ts';
import { isPending } from '#lib/sync/outbox.ts';
import { makePrompt } from '#lib/sync/test-helpers.ts';

// Same contract as entries.test.ts's facade tests: mirror + outbox, then *ask* the engine to
// sync, so these assertions are about the queue rather than a race with it.
vi.mock('#lib/sync/engine.ts', () => ({ engine: { syncNow: vi.fn(() => Promise.resolve()) } }));
vi.mock('#lib/sync/api.ts', () => ({ syncPull: vi.fn(), syncPush: vi.fn() }));

describe('mirror-first prompt facade', () => {
	beforeEach(async () => {
		vi.clearAllMocks();
		await db.prompts.clear();
		await db.outbox.clear();
		await db.meta.clear();
	});

	it('composePrompt mirrors optimistically and queues a create', async () => {
		const created = await composePrompt('journal-1', 'What made you smile today?');

		expect(await getPrompt(created.id)).toMatchObject({
			source: 'custom',
			state: 'pile',
			template_text: 'What made you smile today?',
			rendered_text: 'What made you smile today?'
		});
		const ops = await db.outbox.toArray();
		expect(ops).toHaveLength(1);
		expect(ops[0]).toMatchObject({ entity: 'prompt', action: 'create', entity_id: created.id });
		expect(ops[0].payload).toEqual({ journal_id: 'journal-1', text: 'What made you smile today?' });
	});

	// Phase 2 of public/private questions made `visibility` a required field on `MirrorPrompt`,
	// and gave `composePrompt` a hardcoded `'private'` for it (a Journaler's own question is
	// never a Viewer's ask — see the comment at the call site). Nothing asserted that value
	// anywhere: the test above only checks fields that predate the phase, so a regression that
	// flipped this literal to `'public'` (or dropped it, if the field ever became optional
	// again) would pass every existing test while silently making every self-composed question
	// visible to the whole family by default.
	it('composePrompt always mirrors the server private default, never public', async () => {
		const created = await composePrompt('journal-1', 'What made you smile today?');

		expect(created.visibility).toBe('private');
		expect((await getPrompt(created.id))?.visibility).toBe('private');
	});

	it('composePrompt lands the new question after the existing custom pile', async () => {
		await putPrompt(db, makePrompt({ id: 'c0', source: 'custom', position: 0 }));
		await putPrompt(db, makePrompt({ id: 'c1', source: 'custom', position: 1 }));

		const created = await composePrompt('journal-1', 'Another question?');

		expect(created.position).toBe(2);
	});

	it('composePrompt does not compact a gap in existing custom positions (matches backend max+1)', async () => {
		await putPrompt(db, makePrompt({ id: 'c0', source: 'custom', position: 0 }));
		await putPrompt(db, makePrompt({ id: 'c5', source: 'custom', position: 5 }));

		const created = await composePrompt('journal-1', 'Fills the gap? No.');

		expect(created.position).toBe(6);
	});

	it('composePrompt ignores a custom prompt that has left the pile (offered/answered/skipped) when computing the next position', async () => {
		// pilePrompts (what composePrompt reads) only returns state pile/snoozed, so a custom
		// prompt currently offered at a high position must not be counted -- confirmed
		// intentional per the implementer's note that position is "recomputed from current
		// mirror (pilePrompts) each call", not from every custom row regardless of state.
		await putPrompt(db, makePrompt({ id: 'c0', source: 'custom', position: 0, state: 'pile' }));
		await putPrompt(
			db,
			makePrompt({ id: 'c-offered', source: 'custom', position: 9, state: 'offered' })
		);

		const created = await composePrompt('journal-1', 'Next after the visible pile only');

		expect(created.position).toBe(1);
	});

	it('two composePrompt calls racing land on distinct positions (read+write share one transaction)', async () => {
		// Regression test for a confirmed TOCTOU: composePrompt used to read pilePrompts,
		// compute a position, then write with no transaction spanning the read+write, so two
		// concurrent calls (a double-tap on "Add a question", or two tabs open) could both read
		// the same empty-pile snapshot and collide on position 0. Wrapping the read+write in one
		// `db.transaction('rw', db.prompts, ...)` serializes them via IndexedDB's own readwrite
		// locking, the same pattern `applyPull`/`wipeMirror` already rely on.
		const [a, b] = await Promise.all([
			composePrompt('journal-1', 'Question A'),
			composePrompt('journal-1', 'Question B')
		]);

		expect([a.position, b.position].sort((x, y) => x - y)).toEqual([0, 1]);
	});

	// Phase 7: the Journaler's "My questions" composer calls straight into `composePrompt`, so
	// the offline story of that screen is the offline story of this function. The engine mock
	// resolves without draining anything, which is exactly what the real engine does with no
	// network — `run()` swallows the failure and leaves the op on the durable outbox.
	it('composePrompt with nothing reaching the server still mirrors and still queues', async () => {
		const created = await composePrompt('journal-1', 'What was the house like?');

		expect(created.id).not.toBe('');
		// The screen re-reads the pile straight after composing; offline it must find it.
		expect((await listPile('journal-1')).map((prompt) => prompt.id)).toEqual([created.id]);
		expect(await isPending(db, created.id)).toBe(true);
		expect(syncPush).not.toHaveBeenCalled();
	});

	it('composePrompt keeps every offline question, not just the last one', async () => {
		const first = await composePrompt('journal-1', 'First question?');
		const second = await composePrompt('journal-1', 'Second question?');

		expect((await listPile('journal-1')).map((prompt) => prompt.id)).toEqual([first.id, second.id]);
		expect(await db.outbox.count()).toBe(2);
	});

	it('skipPrompt sets the mirror state and queues a skip op', async () => {
		await putPrompt(db, makePrompt({ id: 'prompt-1', state: 'offered' }));

		await skipPrompt('prompt-1');

		expect((await getPrompt('prompt-1'))?.state).toBe('skipped');
		expect((await db.outbox.toArray())[0]).toMatchObject({
			entity: 'prompt',
			entity_id: 'prompt-1',
			action: 'skip'
		});
	});

	it('snoozePrompt sets state and snooze_until and queues a snooze op', async () => {
		await putPrompt(db, makePrompt({ id: 'prompt-1', state: 'offered' }));

		await snoozePrompt('prompt-1', '2026-02-01T00:00:00Z');

		expect(await getPrompt('prompt-1')).toMatchObject({
			state: 'snoozed',
			snooze_until: '2026-02-01T00:00:00Z'
		});
		expect((await db.outbox.toArray())[0].payload).toEqual({
			snooze_until: '2026-02-01T00:00:00Z'
		});
	});

	it('reorderPrompt updates position and queues a reorder op', async () => {
		await putPrompt(db, makePrompt({ id: 'prompt-1', position: 0 }));

		await reorderPrompt('prompt-1', 4);

		expect((await getPrompt('prompt-1'))?.position).toBe(4);
		expect((await db.outbox.toArray())[0].payload).toEqual({ position: 4 });
	});

	it('retirePrompt marks the mirror row deleted and queues a retire op', async () => {
		await putPrompt(db, makePrompt({ id: 'prompt-1' }));

		await retirePrompt('prompt-1');

		const row = await getPrompt('prompt-1');
		expect(row?.is_deleted).toBe(1);
		expect(row?.deleted_at).not.toBeNull();
		expect((await db.outbox.toArray())[0].action).toBe('retire');
	});

	it('listPile / getOffered read the mirror with no network', async () => {
		await putPrompt(db, makePrompt({ id: 'pile-1', state: 'pile' }));
		await putPrompt(db, makePrompt({ id: 'offered-1', state: 'offered' }));

		expect((await listPile('journal-1')).map((p) => p.id)).toEqual(['pile-1']);
		expect((await getOffered('journal-1'))?.id).toBe('offered-1');
		expect(syncPull).not.toHaveBeenCalled();
		expect(syncPush).not.toHaveBeenCalled();
	});

	it('a write against a prompt the mirror never saw is refused, not invented', async () => {
		await expect(skipPrompt('missing')).rejects.toThrow(/not in the mirror/);
		expect(await db.outbox.count()).toBe(0);
	});

	it('skipPrompt on an already-retired mirror row still applies optimistically (no local state guard)', async () => {
		// Confirms the flagged design decision: the client does not validate FROM-state
		// locally, the server is the source of truth. A stale/retired row must not throw --
		// it should behave exactly like any other row.
		// putPrompt derives is_deleted from deleted_at (toMirrorPrompt), so setting deleted_at
		// alone is enough to land an already-retired row in the mirror.
		await putPrompt(db, makePrompt({ id: 'prompt-1', deleted_at: '2026-01-02T00:00:00Z' }));

		const updated = await skipPrompt('prompt-1');

		expect(updated.state).toBe('skipped');
		expect((await getPrompt('prompt-1'))?.is_deleted).toBe(1);
		expect((await db.outbox.toArray())[0].action).toBe('skip');
	});

	it('reorderPrompt accepts a negative position with no client-side lower bound', async () => {
		await putPrompt(db, makePrompt({ id: 'prompt-1', position: 0 }));

		const updated = await reorderPrompt('prompt-1', -3);

		expect(updated.position).toBe(-3);
		expect((await db.outbox.toArray())[0].payload).toEqual({ position: -3 });
	});

	it('retirePrompt is idempotent: retiring an already-retired row succeeds and re-queues', async () => {
		await putPrompt(db, makePrompt({ id: 'prompt-1' }));

		await retirePrompt('prompt-1');
		await retirePrompt('prompt-1');

		const row = await getPrompt('prompt-1');
		expect(row?.is_deleted).toBe(1);
		// Two retire ops on the same [entity+entity_id+action] coalesce into one queued op.
		expect(await db.outbox.count()).toBe(1);
	});

	// markAnswered (phase 6): the entry's own `create` op carries the truth to the server, so
	// this is deliberately mirror-only with NO outbox op (see the docstring on the function
	// itself). These tests lock that contract down so a future edit that "helpfully" adds an
	// enqueue() call here gets caught immediately.
	describe('markAnswered', () => {
		it('flips an offered prompt to answered and enqueues nothing', async () => {
			await putPrompt(db, makePrompt({ id: 'prompt-1', state: 'offered' }));

			const updated = await markAnswered('prompt-1');

			expect(updated.state).toBe('answered');
			expect((await getPrompt('prompt-1'))?.state).toBe('answered');
			expect(await db.outbox.count()).toBe(0);
		});

		it('has no FROM-state guard: applies to a prompt still sitting in the pile', async () => {
			// Same documented design as skipPrompt/retirePrompt in this file: the client never
			// validates FROM-state locally, the server is the source of truth.
			await putPrompt(db, makePrompt({ id: 'prompt-1', state: 'pile' }));

			const updated = await markAnswered('prompt-1');

			expect(updated.state).toBe('answered');
		});

		it('is idempotent: calling it again on an already-answered prompt succeeds', async () => {
			await putPrompt(db, makePrompt({ id: 'prompt-1', state: 'answered' }));

			const updated = await markAnswered('prompt-1');

			expect(updated.state).toBe('answered');
			expect(await db.outbox.count()).toBe(0);
		});

		it('applies to an already-retired (soft-deleted) mirror row, matching skipPrompt/retirePrompt', async () => {
			await putPrompt(
				db,
				makePrompt({ id: 'prompt-1', state: 'offered', deleted_at: '2026-01-02T00:00:00Z' })
			);

			const updated = await markAnswered('prompt-1');

			expect(updated.state).toBe('answered');
			expect((await getPrompt('prompt-1'))?.is_deleted).toBe(1);
		});

		it('on a prompt the mirror never saw is refused, not invented', async () => {
			await expect(markAnswered('missing')).rejects.toThrow(/not in the mirror/);
			expect(await db.outbox.count()).toBe(0);
		});

		it('on an empty-string id is refused the same way -- guards a malformed ?prompt= query param', async () => {
			// write/+page.svelte reads `page.url.searchParams.get('prompt')`, which returns ''
			// (not null) for a literal "?prompt=" with nothing after the '='. EntryEditor's guard
			// is `answeredPromptId !== null`, so '' passes it and reaches markAnswered here --
			// this confirms the facade itself still refuses cleanly rather than mirroring a
			// bogus '' row.
			await expect(markAnswered('')).rejects.toThrow(/not in the mirror/);
		});

		it('never touches an outbox that already has unrelated ops queued', async () => {
			await putPrompt(db, makePrompt({ id: 'prompt-1', state: 'offered' }));
			await putPrompt(db, makePrompt({ id: 'prompt-2', state: 'offered' }));
			await skipPrompt('prompt-2');
			expect(await db.outbox.count()).toBe(1);

			await markAnswered('prompt-1');

			expect(await db.outbox.count()).toBe(1);
			expect((await db.outbox.toArray())[0]).toMatchObject({
				entity_id: 'prompt-2',
				action: 'skip'
			});
		});

		it('two calls for two distinct prompt ids do not cross-contaminate', async () => {
			await putPrompt(db, makePrompt({ id: 'prompt-a', state: 'offered' }));
			await putPrompt(db, makePrompt({ id: 'prompt-b', state: 'offered' }));

			await Promise.all([markAnswered('prompt-a'), markAnswered('prompt-b')]);

			expect((await getPrompt('prompt-a'))?.state).toBe('answered');
			expect((await getPrompt('prompt-b'))?.state).toBe('answered');
		});
	});

	// getPrompt's miss path: what write/+page.svelte's mirror-only prompt lookup degrades to
	// when a `?prompt=<id>` points at something not (or no longer) in the mirror.
	describe('getPrompt', () => {
		it('returns undefined for an id not in the mirror', async () => {
			expect(await getPrompt('never-synced')).toBeUndefined();
		});

		it('returns the mirror row when present', async () => {
			await putPrompt(db, makePrompt({ id: 'prompt-1', rendered_text: 'What made you laugh?' }));

			expect(await getPrompt('prompt-1')).toMatchObject({ rendered_text: 'What made you laugh?' });
		});
	});
});
