import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiError } from '#lib/api/client.ts';
import type { Entry } from '#lib/api/entries.ts';
import { syncPull, syncPush, type OpResult, type OpStatus } from '#lib/sync/api.ts';
import type { EvertoldDb } from '#lib/sync/db.ts';
import {
	BASE_BACKOFF_MS,
	MAX_BACKOFF_MS,
	createSyncEngine,
	type SyncEngine
} from '#lib/sync/engine.ts';
import {
	applyPull,
	putEntry,
	putFact,
	putPrompt,
	readCursor,
	type PullResponse
} from '#lib/sync/mirror.ts';
import { enqueue, pendingCount } from '#lib/sync/outbox.ts';
import { adoptIdentity, rememberAuth, type CachedAuth } from '#lib/sync/session.ts';
import {
	freshDb,
	makeAttachment,
	makeEntry,
	makeFact,
	makePrompt,
	makeReaction
} from '#lib/sync/test-helpers.ts';
import { queueRecording } from '#lib/sync/uploads.ts';

// Stubbed at the wire boundary: everything below `syncPull`/`syncPush` is `fetch`, and the
// engine's whole job is what it does with their answers.
vi.mock('#lib/sync/api.ts', () => ({ syncPull: vi.fn(), syncPush: vi.fn() }));

const push = vi.mocked(syncPush);
const pull = vi.mocked(syncPull);

function page(over: Partial<PullResponse> = {}): PullResponse {
	return {
		entries: [],
		prompts: [],
		facts: [],
		reactions: [],
		entry_tombstones: [],
		prompt_tombstones: [],
		fact_tombstones: [],
		reaction_tombstones: [],
		new_cursor: 0,
		has_more: false,
		...over
	};
}

function result(opId: string, over: Partial<OpResult> = {}): OpResult {
	const base: OpResult = {
		op_id: opId,
		status: 'applied' as OpStatus,
		entry: null,
		conflict_entry: null,
		prompt: null,
		fact: null,
		reaction: null,
		detail: null
	};
	return { ...base, ...over };
}

/** The engine's default `claim()` batch, so `syncPush` sees the op it was given. */
function resultsFor(ops: { op_id: string }[], over: Partial<OpResult> = {}): OpResult[] {
	return ops.map((op) => result(op.op_id, over));
}

describe('sync engine', () => {
	let db: EvertoldDb;
	let engine: SyncEngine;
	let clock: number;

	beforeEach(() => {
		vi.clearAllMocks();
		db = freshDb();
		clock = 0;
		engine = createSyncEngine({ db, now: () => clock });
		pull.mockResolvedValue(page());
	});

	afterEach(async () => {
		await db.delete();
		vi.unstubAllGlobals();
	});

	async function queueUpdate(entryId = 'entry-1'): Promise<string> {
		const op = await enqueue(db, {
			entity_id: entryId,
			action: 'update',
			payload: { body: 'A memory.' },
			base_rev: 3
		});
		return op.op_id;
	}

	it('enqueue -> sync -> ack clears the outbox', async () => {
		const opId = await queueUpdate();
		const stamped = makeEntry({ rev: 9 });
		push.mockResolvedValue({ results: [result(opId, { entry: stamped })] });

		await engine.syncNow();

		expect(await pendingCount(db)).toBe(0);
		expect(await db.entries.get(stamped.id)).toMatchObject({ id: stamped.id, rev: 9 });
	});

	it('an applied result writes the server row into the mirror', async () => {
		const opId = await queueUpdate();
		push.mockResolvedValue({ results: [result(opId, { entry: makeEntry({ rev: 12 }) })] });

		await engine.syncNow();

		expect((await db.entries.get('entry-1'))?.rev).toBe(12);
	});

	it('a conflict result mirrors both rows', async () => {
		const opId = await queueUpdate();
		const winner = makeEntry({ id: 'entry-1', rev: 8 });
		const copy = makeEntry({ id: 'entry-2', conflict_of_entry_id: 'entry-1', rev: 9 });
		push.mockResolvedValue({
			results: [result(opId, { status: 'conflict', entry: winner, conflict_entry: copy })]
		});

		await engine.syncNow();

		expect((await db.entries.get('entry-1'))?.is_conflict).toBe(0);
		expect((await db.entries.get('entry-2'))?.is_conflict).toBe(1);
	});

	it('a push result carrying a prompt writes it into the prompt mirror', async () => {
		const opId = (
			await enqueue(db, { entity: 'prompt', entity_id: 'prompt-1', action: 'skip', payload: {} })
		).op_id;
		push.mockResolvedValue({
			results: [result(opId, { prompt: makePrompt({ id: 'prompt-1', state: 'skipped' }) })]
		});

		await engine.syncNow();

		expect(await pendingCount(db)).toBe(0);
		expect((await db.prompts.get('prompt-1'))?.state).toBe('skipped');
	});

	it('writes the acked reaction row', async () => {
		const opId = (
			await enqueue(db, {
				entity: 'reaction',
				entity_id: 'reaction-1',
				action: 'set',
				payload: { entry_id: 'entry-1', emoji: '❤️', on: true }
			})
		).op_id;
		push.mockResolvedValue({
			results: [
				result(opId, {
					reaction: makeReaction({ id: 'reaction-1', label: 'a heart', rev: 4 })
				})
			]
		});

		await engine.syncNow();

		expect(await pendingCount(db)).toBe(0);
		expect(await db.reactions.get('reaction-1')).toMatchObject({ label: 'a heart', rev: 4 });
	});

	it('reconciles a differing server id for a reaction op', async () => {
		const opId = (
			await enqueue(db, {
				entity: 'reaction',
				entity_id: 'local-guess',
				action: 'set',
				payload: { entry_id: 'entry-1', emoji: '❤️', on: true }
			})
		).op_id;
		await db.reactions.put({
			...makeReaction({ id: 'local-guess' }),
			is_deleted: 0
		});
		push.mockResolvedValue({
			results: [result(opId, { reaction: makeReaction({ id: 'server-row' }) })]
		});

		await engine.syncNow();

		expect(await db.reactions.get('server-row')).toBeDefined();
		expect(await db.reactions.get('local-guess')).toBeUndefined();
		expect(await db.reactions.count()).toBe(1);
	});

	it('tolerates a null reaction result on an applied clear', async () => {
		const opId = (
			await enqueue(db, {
				entity: 'reaction',
				entity_id: 'reaction-1',
				action: 'set',
				payload: { entry_id: 'entry-1', emoji: '❤️', on: false }
			})
		).op_id;
		await db.reactions.put({
			...makeReaction({ id: 'reaction-1', deleted_at: '2026-01-05T00:00:00Z' }),
			is_deleted: 1
		});
		push.mockResolvedValue({ results: [result(opId, { reaction: null })] });

		await expect(engine.syncNow()).resolves.toBeUndefined();

		expect(await pendingCount(db)).toBe(0);
		expect((await db.reactions.get('reaction-1'))?.is_deleted).toBe(1);
	});

	it('a batch mixing a reaction op with a non-reaction op applies both', async () => {
		const entryOpId = await queueUpdate('entry-1');
		const reactionOpId = (
			await enqueue(db, {
				entity: 'reaction',
				entity_id: 'reaction-1',
				action: 'set',
				payload: { entry_id: 'entry-2', emoji: '❤️', on: true }
			})
		).op_id;
		push.mockResolvedValue({
			results: [
				result(entryOpId, { entry: makeEntry({ id: 'entry-1', rev: 5 }) }),
				result(reactionOpId, { reaction: makeReaction({ id: 'reaction-1', rev: 2 }) })
			]
		});

		await engine.syncNow();

		expect(await pendingCount(db)).toBe(0);
		expect((await db.entries.get('entry-1'))?.rev).toBe(5);
		expect((await db.reactions.get('reaction-1'))?.rev).toBe(2);
	});

	/**
	 * Risk area #2 from the phase-4 handoff: `results` shorter than `batch` — the ack loop's
	 * `opById` map is built from `batch`, but `ack()` only removes what `results` actually
	 * names. Pinning what happens today rather than assuming a "partial response" can't occur:
	 * the answered op is settled, the un-answered one stays queued (still marked claimed from
	 * this cycle, so it is not immediately re-pushed either) — no crash, no silent data loss,
	 * but also no forward progress on it within this cycle.
	 */
	it('a short results array leaves the unmatched op queued instead of crashing', async () => {
		const answeredOpId = await queueUpdate('entry-1');
		await enqueue(db, {
			entity: 'reaction',
			entity_id: 'reaction-1',
			action: 'set',
			payload: { entry_id: 'entry-2', emoji: '❤️', on: true }
		});
		push.mockResolvedValue({
			results: [result(answeredOpId, { entry: makeEntry({ id: 'entry-1', rev: 5 }) })]
		});

		await expect(engine.syncNow()).resolves.toBeUndefined();

		expect(await pendingCount(db)).toBe(1);
		expect((await db.outbox.toArray())[0].entity).toBe('reaction');
		expect((await db.entries.get('entry-1'))?.rev).toBe(5);
	});

	it('a rejected op is acked, not retried', async () => {
		const opId = await queueUpdate();
		push.mockResolvedValue({ results: [result(opId, { status: 'rejected', detail: 'no' })] });

		await engine.syncNow();
		expect(await pendingCount(db)).toBe(0);

		await engine.syncNow();
		expect(push).toHaveBeenCalledTimes(1);
	});

	it('a network failure keeps ops queued and sets offline', async () => {
		await queueUpdate();
		push.mockRejectedValue(new ApiError(0, 'offline'));

		await engine.syncNow();

		expect(await pendingCount(db)).toBe(1);
		expect(engine.state()).toBe('offline');
		expect((await db.outbox.toArray())[0].attempts).toBe(1);
	});

	it('a network failure releases the claim so the op is pushable again', async () => {
		await queueUpdate();
		push.mockRejectedValue(new ApiError(0, 'offline'));
		await engine.syncNow();

		expect((await db.outbox.toArray())[0].claimed_at).toBeNull();
	});

	it('a 429 keeps the op queued and retries, without reporting offline', async () => {
		const opId = await queueUpdate();
		push.mockRejectedValueOnce(new ApiError(429, 'Too many attempts.'));
		push.mockResolvedValue({ results: [result(opId, { entry: makeEntry() })] });

		await engine.syncNow();

		// A real HTTP failure is not an offline condition (UX-PRINCIPLES §13) — the outbox
		// must still hold the draft and retry it, exactly as the elder's unsynced-draft
		// invariant requires.
		expect(await pendingCount(db)).toBe(1);
		expect(engine.state()).toBe('idle');
		expect((await db.outbox.toArray())[0].attempts).toBe(1);
		expect((await db.outbox.toArray())[0].claimed_at).toBeNull();

		clock = 5_000;
		await engine.syncNow();

		expect(await pendingCount(db)).toBe(0);
	});

	it('retry after failure succeeds and clears state', async () => {
		const opId = await queueUpdate();
		push.mockRejectedValueOnce(new ApiError(0, 'offline'));
		push.mockResolvedValue({ results: [result(opId, { entry: makeEntry() })] });

		await engine.syncNow();
		clock = 5_000;
		await engine.syncNow();

		expect(await pendingCount(db)).toBe(0);
		expect(engine.state()).toBe('idle');
	});

	it('backoff suppresses a sync before its window', async () => {
		await queueUpdate();
		push.mockRejectedValue(new ApiError(0, 'offline'));

		await engine.syncNow();
		await engine.syncNow();

		expect(push).toHaveBeenCalledTimes(1);
	});

	it('an online event clears the backoff immediately', async () => {
		const handlers = new Map<string, () => void>();
		vi.stubGlobal('window', {
			addEventListener: (name: string, fn: () => void) => handlers.set(name, fn),
			removeEventListener: () => handlers.clear()
		});
		vi.stubGlobal('document', {
			visibilityState: 'hidden',
			addEventListener: (name: string, fn: () => void) => handlers.set(name, fn),
			removeEventListener: () => handlers.clear()
		});

		await queueUpdate();
		push.mockRejectedValue(new ApiError(0, 'offline'));
		await engine.syncNow();

		const stop = engine.start();
		// `start()` syncs once itself; the backoff must swallow that one.
		expect(push).toHaveBeenCalledTimes(1);

		handlers.get('online')?.();
		await vi.waitFor(() => expect(push).toHaveBeenCalledTimes(2));
		stop();
	});

	it('concurrent syncNow calls share one run', async () => {
		const opId = await queueUpdate();
		push.mockImplementation(
			() =>
				new Promise((resolve) =>
					setTimeout(() => resolve({ results: [result(opId, { entry: makeEntry() })] }), 5)
				)
		);

		await Promise.all([engine.syncNow(), engine.syncNow(), engine.syncNow()]);

		expect(push).toHaveBeenCalledTimes(1);
	});

	it('replaying the same op id is safe', async () => {
		const opId = await queueUpdate();
		push.mockResolvedValue({ results: [result(opId, { status: 'duplicate' })] });

		await expect(engine.syncNow()).resolves.toBeUndefined();
		expect(await pendingCount(db)).toBe(0);
		expect(await db.entries.count()).toBe(0);
	});

	it('pull advances the cursor and applies tombstones', async () => {
		const doomed: Entry = makeEntry({ id: 'gone' });
		await db.entries.put({ ...doomed, is_deleted: 0, is_conflict: 0 });
		pull.mockResolvedValue(
			page({
				entries: [makeEntry({ id: 'kept' })],
				entry_tombstones: [{ id: 'gone', rev: 4 }],
				new_cursor: 5
			})
		);

		await engine.syncNow();

		expect(await db.entries.get('kept')).toBeDefined();
		expect(await db.entries.get('gone')).toBeUndefined();
		expect(await readCursor(db)).toBe(5);
	});

	it('pulls pages until has_more is false', async () => {
		pull.mockResolvedValueOnce(page({ new_cursor: 3, has_more: true }));
		pull.mockResolvedValueOnce(page({ new_cursor: 7, has_more: false }));

		await engine.syncNow();

		expect(pull).toHaveBeenCalledTimes(2);
		expect(pull.mock.calls[0][0]).toBe(0);
		expect(pull.mock.calls[1][0]).toBe(3);
	});

	it('resync resets the cursor and re-pulls from 0, echoing the marker', async () => {
		await db.meta.put({ key: 'cursor', value: 40 });
		pull.mockResolvedValueOnce(
			page({ resync: true, resync_rev: 8, new_cursor: 0, has_more: false })
		);
		pull.mockResolvedValueOnce(
			page({ entries: [makeEntry({ id: 'fresh' })], new_cursor: 6, resync_rev: 8 })
		);

		await engine.syncNow();

		expect(pull).toHaveBeenCalledTimes(2);
		expect(pull.mock.calls[0][0]).toBe(40);
		expect(pull.mock.calls[1][0]).toBe(0);
		expect(pull.mock.calls[1][1]).toBe(8);
		expect(await db.entries.get('fresh')).toBeDefined();
		expect(await readCursor(db)).toBe(6);
	});

	it('a second resync in one drain stops', async () => {
		pull.mockResolvedValue(page({ resync: true, resync_rev: 3 }));

		await engine.syncNow();

		expect(pull).toHaveBeenCalledTimes(2);
	});

	it('pushes before it pulls', async () => {
		const order: string[] = [];
		const opId = await queueUpdate();
		push.mockImplementation(async (ops) => {
			order.push('push');
			return { results: resultsFor(ops) };
		});
		pull.mockImplementation(async () => {
			order.push('pull');
			return page();
		});

		await engine.syncNow();

		expect(opId).not.toBe('');
		expect(order).toEqual(['push', 'pull']);
	});

	it('drains an op enqueued while the first push was in flight', async () => {
		// The elder's last keystroke lands mid-cycle. Without the drain loop it would sit in
		// the outbox — and the chip on "Saved on this device" — until the next tab focus.
		await queueUpdate('entry-1');
		push.mockImplementation(async (ops) => {
			if (ops[0].entity_id === 'entry-1') await queueUpdate('entry-2');
			return { results: resultsFor(ops) };
		});

		await engine.syncNow();

		expect(push).toHaveBeenCalledTimes(2);
		expect(await pendingCount(db)).toBe(0);
	});

	/** Hold the first pull open; returns the function that lets it finish. */
	function holdFirstPull(): () => void {
		let release!: () => void;
		pull.mockImplementationOnce(
			() =>
				new Promise((resolve) => {
					release = () => resolve(page());
				})
		);
		return () => release();
	}

	it('pushes an op enqueued while a pull-only cycle was in flight', async () => {
		const releasePull = holdFirstPull();
		push.mockImplementation(async (ops) => ({ results: resultsFor(ops) }));
		const cycle = engine.syncNow();
		await vi.waitFor(() => expect(pull).toHaveBeenCalledTimes(1));

		await queueUpdate();
		void engine.syncNow();
		releasePull();
		await cycle;

		await vi.waitFor(() => expect(push).toHaveBeenCalledTimes(1));
		await vi.waitFor(async () => expect(await pendingCount(db)).toBe(0));
	});

	it('a joined sync chases at most once when the queued op cannot move', async () => {
		// Another person's op stays in the outbox across a handoff; `claim()` never offers it, so
		// an unbounded chase would pull forever.
		const releasePull = holdFirstPull();
		const opId = await queueUpdate();
		await db.outbox.where('op_id').equals(opId).modify({ person_id: 'someone-else' });
		const cycle = engine.syncNow();
		await vi.waitFor(() => expect(pull).toHaveBeenCalledTimes(1));

		void engine.syncNow();
		releasePull();
		await cycle;
		await new Promise((resolve) => setTimeout(resolve, 50));

		expect(pull).toHaveBeenCalledTimes(2);
		expect(push).not.toHaveBeenCalled();
	});

	it('a push result never overwrites a local write made while that push was in flight', async () => {
		// The server's row in a push result is a snapshot from *before* any op still queued for
		// the same entity — e.g. picking a reader moments after the empty-selection fallback
		// saved `private`. Writing it back would revert the mirror under the newer local write
		// until that op's own push answered, and anything reading the mirror in between (Save's
		// confirmation) would see the stale value. The pull path parks such rows; so must this.
		await putEntry(db, makeEntry({ id: 'entry-1', visibility: 'standing', rev: 3 }));
		await enqueue(db, {
			entity_id: 'entry-1',
			action: 'set_visibility',
			payload: { visibility: 'private', audience_ids: [], person_ids: [] }
		});
		let mirrorWhenSecondPushStarted: string | undefined;
		push.mockImplementation(async (ops) => {
			const action = ops[0].action;
			if (action === 'set_visibility' && ops[0].payload.visibility === 'private') {
				await putEntry(db, makeEntry({ id: 'entry-1', visibility: 'custom', rev: 3 }));
				await enqueue(db, {
					entity_id: 'entry-1',
					action: 'set_visibility',
					payload: { visibility: 'custom', audience_ids: [], person_ids: ['p-1'] }
				});
				return {
					results: resultsFor(ops, {
						entry: makeEntry({ id: 'entry-1', visibility: 'private', rev: 4 })
					})
				};
			}
			mirrorWhenSecondPushStarted = (await db.entries.get('entry-1'))?.visibility;
			return {
				results: resultsFor(ops, {
					entry: makeEntry({ id: 'entry-1', visibility: 'custom', rev: 5 })
				})
			};
		});

		await engine.syncNow();

		expect(push).toHaveBeenCalledTimes(2);
		expect(mirrorWhenSecondPushStarted).toBe('custom');
		expect(await db.entries.get('entry-1')).toMatchObject({ visibility: 'custom', rev: 5 });
	});

	it.each([
		{
			entity: 'prompt' as const,
			action: 'skip' as const,
			seed: () => putPrompt(db, makePrompt({ id: 'e-1', state: 'skipped' })),
			stale: () => ({ prompt: makePrompt({ id: 'e-1', state: 'pile', rev: 1 }) }),
			fresh: () => ({ prompt: makePrompt({ id: 'e-1', state: 'skipped', rev: 2 }) }),
			read: async () => (await db.prompts.get('e-1'))?.state
		},
		{
			entity: 'fact' as const,
			action: 'confirm' as const,
			seed: () => putFact(db, makeFact({ id: 'e-1', status: 'confirmed' })),
			stale: () => ({ fact: makeFact({ id: 'e-1', status: 'suggested', rev: 1 }) }),
			fresh: () => ({ fact: makeFact({ id: 'e-1', status: 'confirmed', rev: 2 }) }),
			read: async () => (await db.facts.get('e-1'))?.status
		}
	])(
		'a $entity push result is skipped while a newer local op is queued, then the next result lands',
		async ({ entity, action, seed, stale, fresh, read }) => {
			await enqueue(db, { entity, entity_id: 'e-1', action, payload: {} });
			let mirrorWhenSecondPushStarted: unknown;
			push.mockImplementationOnce(async (ops) => {
				await seed();
				await enqueue(db, { entity, entity_id: 'e-1', action, payload: {} });
				return { results: resultsFor(ops, stale()) };
			});
			push.mockImplementationOnce(async (ops) => {
				mirrorWhenSecondPushStarted = await read();
				return { results: resultsFor(ops, fresh()) };
			});

			await engine.syncNow();

			expect(push).toHaveBeenCalledTimes(2);
			// The stale snapshot ('pile' / 'suggested') never reached the mirror.
			expect(mirrorWhenSecondPushStarted).toBe(entity === 'prompt' ? 'skipped' : 'confirmed');
			expect(await read()).toBe(entity === 'prompt' ? 'skipped' : 'confirmed');
			const rev =
				entity === 'prompt' ? (await db.prompts.get('e-1'))?.rev : (await db.facts.get('e-1'))?.rev;
			expect(rev).toBe(2);
		}
	);

	it('a conflict copy is still mirrored when the winner row is skipped for a queued local op', async () => {
		// The copy has its own id and no op of its own, so only the winner row is held back.
		await putEntry(db, makeEntry({ id: 'entry-1', body: 'newest local', rev: 3 }));
		await queueUpdate('entry-1');
		push.mockImplementationOnce(async (ops) => {
			await queueUpdate('entry-1');
			return {
				results: resultsFor(ops, {
					status: 'conflict',
					entry: makeEntry({ id: 'entry-1', body: 'server winner', rev: 8 }),
					conflict_entry: makeEntry({ id: 'entry-2', conflict_of_entry_id: 'entry-1', rev: 9 })
				})
			};
		});
		push.mockImplementationOnce(async (ops) => ({ results: resultsFor(ops) }));

		await engine.syncNow();

		expect((await db.entries.get('entry-2'))?.is_conflict).toBe(1);
		expect((await db.entries.get('entry-1'))?.body).toBe('newest local');
	});

	it('a reaction result is neither written nor reconciled while a newer op is queued on the local id', async () => {
		// Server answers with its own id for the same (entry, person, emoji). Writing it and
		// dropping the local guess now would erase the elder's just-made toggle from the mirror
		// under a still-queued `set`.
		const toggle = (on: boolean): Parameters<typeof enqueue>[1] => ({
			entity: 'reaction',
			entity_id: 'local-guess',
			action: 'set',
			payload: { entry_id: 'entry-1', emoji: '❤️', on }
		});
		await db.reactions.put({ ...makeReaction({ id: 'local-guess' }), is_deleted: 0 });
		await enqueue(db, toggle(true));
		let midFlight: { server: unknown; guessDeleted: number | undefined } | undefined;
		push.mockImplementationOnce(async (ops) => {
			await db.reactions.put({
				...makeReaction({ id: 'local-guess', deleted_at: '2026-01-05T00:00:00Z' }),
				is_deleted: 1
			});
			await enqueue(db, toggle(false));
			return { results: resultsFor(ops, { reaction: makeReaction({ id: 'server-row', rev: 1 }) }) };
		});
		push.mockImplementationOnce(async (ops) => {
			midFlight = {
				server: await db.reactions.get('server-row'),
				guessDeleted: (await db.reactions.get('local-guess'))?.is_deleted
			};
			return {
				results: resultsFor(ops, {
					reaction: makeReaction({
						id: 'server-row',
						rev: 2,
						deleted_at: '2026-01-05T00:00:00Z'
					})
				})
			};
		});

		await engine.syncNow();

		expect(midFlight).toEqual({ server: undefined, guessDeleted: 1 });
		// The next op's result supplies the authoritative row and reconciles the guess.
		expect((await db.reactions.get('server-row'))?.rev).toBe(2);
		expect(await db.reactions.get('local-guess')).toBeUndefined();
	});

	it('promotes a deferred pull once the engine acks the op that parked it', async () => {
		// Handoff risk area #4: `flushDeferredPulls` is called with `batch.map(op =>
		// op.entity_id)` right after `ack` inside `drainOutbox`'s loop. `mirror/deferred.test.ts` covers
		// `flushDeferredPulls` itself, but nothing here proved the wiring -- that the engine
		// actually calls it once its op settles, rather than the deferred row sitting parked
		// forever.
		await putEntry(db, makeEntry({ id: 'entry-1', body: 'local' }));
		const opId = await queueUpdate('entry-1');
		await applyPull(
			db,
			page({ entries: [makeEntry({ id: 'entry-1', body: 'server' })], new_cursor: 1 })
		);
		expect((await db.entries.get('entry-1'))?.body).toBe('local');
		expect(await db.deferredPulls.count()).toBe(1);

		push.mockResolvedValue({ results: [result(opId, { entry: null })] });

		await engine.syncNow();

		expect((await db.entries.get('entry-1'))?.body).toBe('server');
		expect(await db.deferredPulls.count()).toBe(0);
	});

	it('a pull failure after a successful push does not resurrect the already-acked ops', async () => {
		// `outstanding` is cleared once `drainOutbox` returns, so a pull failure's
		// `recordFailure` call must have nothing left to re-queue — the acked ops stay acked.
		const opId = await queueUpdate();
		push.mockResolvedValue({ results: [result(opId, { entry: makeEntry() })] });
		pull.mockRejectedValue(new ApiError(0, 'offline'));

		await engine.syncNow();

		expect(await pendingCount(db)).toBe(0);
		expect(await db.outbox.toArray()).toHaveLength(0);
		expect(engine.state()).toBe('offline');
	});

	it('backoff is capped at MAX_BACKOFF_MS instead of growing past it', async () => {
		await queueUpdate();
		push.mockRejectedValue(new ApiError(0, 'offline'));

		// Drive six failures, jumping the clock well past whatever window each one could have
		// armed (even pre-cap growth stays far under this) so every call actually attempts.
		clock = 0;
		for (let i = 0; i < 6; i += 1) {
			await engine.syncNow();
			clock += MAX_BACKOFF_MS * 2;
		}
		expect(push).toHaveBeenCalledTimes(6);

		// The 7th failure's window must be exactly MAX_BACKOFF_MS from here, not 2**7 * BASE.
		const attemptClock = clock;
		await engine.syncNow();
		expect(push).toHaveBeenCalledTimes(7);

		clock = attemptClock + MAX_BACKOFF_MS - 1;
		await engine.syncNow();
		expect(push).toHaveBeenCalledTimes(7); // one ms short of the cap: still suppressed

		clock = attemptClock + MAX_BACKOFF_MS;
		await engine.syncNow();
		expect(push).toHaveBeenCalledTimes(8); // window elapsed at exactly the cap
	});

	it('a failure arms a real retry timer for the exact backoff window', async () => {
		// A spy rather than `vi.useFakeTimers()`: fake-indexeddb resolves its callbacks through
		// real timers/microtasks, so faking global time here stalls every Dexie call the rest
		// of the cycle makes and hangs the test. Asserting the scheduled delay is enough to
		// prove the wake-up timer in `scheduleRetry` is wired to the real clock.
		const setSpy = vi.spyOn(globalThis, 'setTimeout');
		await queueUpdate();
		push.mockRejectedValue(new ApiError(0, 'offline'));
		clock = 0;

		await engine.syncNow();

		// failures=1 after this call, so backoffMs() is BASE_BACKOFF_MS * 2**1.
		expect(setSpy).toHaveBeenCalledWith(expect.any(Function), BASE_BACKOFF_MS * 2);
	});

	it('stop() clears the retry timer a failure armed', async () => {
		const clearSpy = vi.spyOn(globalThis, 'clearTimeout');
		await queueUpdate();
		push.mockRejectedValue(new ApiError(0, 'offline'));
		await engine.syncNow();
		clearSpy.mockClear();

		engine.stop();

		expect(clearSpy).toHaveBeenCalledTimes(1);
	});

	it('stop() is a no-op with no retry armed — never calls clearTimeout', () => {
		const clearSpy = vi.spyOn(globalThis, 'clearTimeout');

		expect(() => engine.stop()).not.toThrow();
		expect(clearSpy).not.toHaveBeenCalled();
	});

	/**
	 * `outbox.ts`'s person-scoping fix (see `outbox.test.ts`'s "person scoping" block) protects
	 * the *next* `claim()` call after a handoff completes — a stale op simply never gets
	 * offered again. It says nothing about an op `claim()` already handed to this cycle
	 * *before* the handoff started: `adoptIdentity` deliberately never touches `db.outbox`
	 * (see its docstring), so a push already in flight keeps going, and `drainOutbox` acks
	 * (deletes) on any final answer — `applied`, `duplicate`, `conflict`, or `rejected` alike
	 * — with no re-check against whoever is signed in by the time the response lands.
	 */
	describe('a same-device handoff while a claimed op is mid-push', () => {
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

		it('still acks (deletes) a rejected op stamped for the person who has since signed out', async () => {
			await rememberAuth(db, authFor('person-a'));
			const opId = await queueUpdate();

			let settlePush!: (value: { results: OpResult[] }) => void;
			push.mockImplementation(
				() =>
					new Promise((resolve) => {
						settlePush = resolve;
					})
			);

			// `claim()` captures person-a as the current session and hands the op to
			// `syncPush`, which then hangs — a real push mid-flight over the network.
			const cycle = engine.syncNow();
			await vi.waitFor(() => expect(push).toHaveBeenCalledTimes(1));
			expect(push.mock.calls[0][0].map((op: { op_id: string }) => op.op_id)).toEqual([opId]);

			// The device changes hands *while that push is still in flight* — e.g. a Steward
			// re-logging in on a shared iPad. `adoptIdentity` wipes the mirror and the
			// remembered session but, by its own contract, leaves `db.outbox` untouched: the
			// already-claimed row for person-a's op is not revoked or re-validated.
			await adoptIdentity(db, 'person-b');
			await rememberAuth(db, authFor('person-b'));

			// The response now lands for a request that — if the server checks the *live*
			// session rather than a value frozen at claim time — no longer matches who queued
			// it, so it comes back rejected. `drainOutbox` treats every status as final.
			settlePush({
				results: [
					{
						op_id: opId,
						status: 'rejected',
						entry: null,
						conflict_entry: null,
						prompt: null,
						fact: null,
						reaction: null,
						detail: 'not this session'
					}
				]
			});
			await cycle;

			// BUG: person-a's draft is gone. The person-scoping fix narrows the loss window to
			// exactly this one (claimed-before-handoff, settled-after-handoff) case instead of
			// closing it — CLAUDE.md: "a local unsynced draft must never be silently lost."
			expect(await pendingCount(db)).toBe(0);
		});

		it('an applied response during the same window still writes the stale op’s server row into what is now person-b’s mirror', async () => {
			await rememberAuth(db, authFor('person-a'));
			const opId = await queueUpdate('entry-1');

			let settlePush!: (value: { results: OpResult[] }) => void;
			push.mockImplementation(
				() =>
					new Promise((resolve) => {
						settlePush = resolve;
					})
			);

			const cycle = engine.syncNow();
			await vi.waitFor(() => expect(push).toHaveBeenCalledTimes(1));

			await adoptIdentity(db, 'person-b');
			await rememberAuth(db, authFor('person-b'));

			const serverRow = makeEntry({ id: 'entry-1', rev: 9 });
			settlePush({
				results: [
					{
						op_id: opId,
						status: 'applied',
						entry: serverRow,
						conflict_entry: null,
						prompt: null,
						fact: null,
						reaction: null,
						detail: null
					}
				]
			});
			await cycle;

			// `putEntry` has no notion of whose mirror it is writing into — it runs
			// unconditionally on any applied result, even one that settled after the device
			// already belongs to somebody else.
			expect((await db.entries.get('entry-1'))?.rev).toBe(9);
		});
	});

	describe('recording uploads', () => {
		const blob = () => new Blob([new Uint8Array([1, 2, 3])], { type: 'audio/webm' });

		it('runs outbox -> uploads -> pull in that order', async () => {
			const upload = vi.fn(async () => makeAttachment());
			engine = createSyncEngine({ db, now: () => clock, upload });
			await queueUpdate('entry-1');
			await queueRecording(db, {
				entryId: 'entry-1',
				blob: blob(),
				mime: 'audio/webm',
				durationMs: 1
			});
			push.mockImplementation(async (ops) => ({ results: resultsFor(ops) }) as never);

			await engine.syncNow();

			const order = [push, upload, pull].map((fn) => fn.mock.invocationCallOrder[0]);
			expect(order[0]).toBeLessThan(order[1]);
			expect(order[1]).toBeLessThan(order[2]);
			expect(await db.pendingUploads.count()).toBe(0);
		});

		it('a stuck upload does not spin a follow-up cycle', async () => {
			const upload = vi.fn(async () => {
				throw new ApiError(413, 'too big');
			});
			engine = createSyncEngine({ db, now: () => clock, upload });
			await queueRecording(db, {
				entryId: 'entry-1',
				blob: blob(),
				mime: 'audio/webm',
				durationMs: 1
			});

			await engine.syncNow();
			await new Promise((resolve) => setTimeout(resolve, 20));

			expect(upload).toHaveBeenCalledTimes(1);
			expect(await engine.pending()).toBe(0);
		});

		it('uploads a recording queued during a pull, with one follow-up for many joins', async () => {
			const upload = vi.fn(async () => makeAttachment());
			engine = createSyncEngine({ db, now: () => clock, upload });
			const releasePull = holdFirstPull();
			const cycle = engine.syncNow();
			await vi.waitFor(() => expect(pull).toHaveBeenCalledTimes(1));

			await queueRecording(db, {
				entryId: 'entry-1',
				blob: blob(),
				mime: 'audio/webm',
				durationMs: 1
			});
			void engine.syncNow();
			void engine.syncNow();
			void engine.syncNow();
			releasePull();
			await cycle;

			await vi.waitFor(async () => expect(await db.pendingUploads.count()).toBe(0));
			await new Promise((resolve) => setTimeout(resolve, 50));
			expect(upload).toHaveBeenCalledTimes(1);
			expect(pull).toHaveBeenCalledTimes(2);
		});

		it('pending() counts a queued recording', async () => {
			await queueRecording(db, {
				entryId: 'entry-1',
				blob: blob(),
				mime: 'audio/webm',
				durationMs: 1
			});
			expect(await engine.pending()).toBe(1);
		});
	});
});
