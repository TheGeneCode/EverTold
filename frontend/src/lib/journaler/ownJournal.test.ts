import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fetchMe } from '#lib/api/auth.ts';
import { listJournals, type Journal } from '#lib/api/journals.ts';
import { openOwnJournal, ownJournalId } from '#lib/journaler/ownJournal.ts';
import { readAuth } from '#lib/sync/session.ts';
import type { CachedAuth } from '#lib/sync/session.ts';

// This suite runs in the `node` project, which has no real IndexedDB (see vite.config.ts) —
// `#lib/sync/db` is never imported directly, only through the mocked `readAuth`.
vi.mock('#lib/api/auth.ts', () => ({ fetchMe: vi.fn() }));
vi.mock('#lib/api/journals.ts', () => ({ listJournals: vi.fn() }));
vi.mock('#lib/sync/session.ts', () => ({ readAuth: vi.fn() }));

const me = vi.mocked(fetchMe);
const journals = vi.mocked(listJournals);
const cached = vi.mocked(readAuth);

function journal(over: Partial<Journal> = {}): Journal {
	return {
		id: 'journal-1',
		journaler_person_id: 'person-1',
		journaler_display_name: 'A Journaler',
		title: 'A Journal',
		default_audience_id: null,
		cadence: 'off',
		cadence_n: null,
		timezone: 'UTC',
		created_at: '2026-01-01T00:00:00Z',
		...over
	};
}

function auth(over: Partial<CachedAuth> = {}): CachedAuth {
	return {
		status: { setup_complete: true, signed_in: true },
		person_id: 'person-1',
		journal_id: 'journal-1',
		is_steward: false,
		display_name: 'A',
		has_grants: false,
		default_surface: null,
		...over
	};
}

function person() {
	return {
		id: 'person-1',
		display_name: 'A',
		is_steward: false,
		email: null,
		phone: null,
		default_surface: null
	};
}

describe('ownJournalId', () => {
	beforeEach(() => {
		vi.clearAllMocks();
	});

	it('returns the cached journal id with no network call', async () => {
		cached.mockResolvedValue(auth({ journal_id: 'journal-1' }));

		expect(await ownJournalId()).toBe('journal-1');
		expect(me).not.toHaveBeenCalled();
		expect(journals).not.toHaveBeenCalled();
	});

	it('falls back to the network when nothing is cached', async () => {
		cached.mockResolvedValue(null);
		me.mockResolvedValue(person());
		journals.mockResolvedValue([journal({ journaler_person_id: 'person-1' })]);

		expect(await ownJournalId()).toBe('journal-1');
		expect(me).toHaveBeenCalledTimes(1);
		expect(journals).toHaveBeenCalledTimes(1);
	});

	it('returns null when no journal belongs to this person', async () => {
		cached.mockResolvedValue(null);
		me.mockResolvedValue(person());
		journals.mockResolvedValue([journal({ journaler_person_id: 'someone-else' })]);

		expect(await ownJournalId()).toBeNull();
	});

	it('returns null from an empty journal list rather than throwing', async () => {
		cached.mockResolvedValue(null);
		me.mockResolvedValue(person());
		journals.mockResolvedValue([]);

		expect(await ownJournalId()).toBeNull();
	});

	it('propagates a network failure when nothing is cached to fall back on', async () => {
		cached.mockResolvedValue(null);
		me.mockRejectedValue(new Error('offline'));
		journals.mockResolvedValue([]);

		await expect(ownJournalId()).rejects.toThrow('offline');
	});

	it('a cached Viewer answer (journal_id null) still asks the network, not just hidden cache', async () => {
		// Characterizes the actual guard: `cached.journal_id !== null` is part of the cache-hit
		// condition, so a remembered Viewer (who legitimately has no journal) does NOT
		// short-circuit here — every call re-asks the network. That contradicts this function's
		// own docstring ("The network is only asked when nothing was remembered"), and means a
		// Viewer opening this code path offline gets a network error instead of the cached
		// `null` it already has on hand. Still not reachable from the UI — the `(viewer)` routes
		// read `readAuth` and `cachedJournals` directly — but worth a look before anything does
		// wire a Viewer screen through this function.
		cached.mockResolvedValue(auth({ journal_id: null }));
		me.mockResolvedValue(person());
		journals.mockResolvedValue([]);

		expect(await ownJournalId()).toBeNull();
		expect(me).toHaveBeenCalledTimes(1);
	});
});

describe('openOwnJournal', () => {
	beforeEach(() => {
		vi.resetAllMocks();
	});

	it('hands a cached id to onJournal, then settles', async () => {
		cached.mockResolvedValue(auth({ journal_id: 'journal-1' }));
		const order: string[] = [];
		const onJournal = vi.fn(async () => {
			await Promise.resolve();
			order.push('journal');
		});
		const onFailed = vi.fn();
		const onSettled = vi.fn(() => order.push('settled'));

		await openOwnJournal({ onJournal, onFailed, onSettled });

		expect(onJournal).toHaveBeenCalledTimes(1);
		expect(onJournal).toHaveBeenCalledWith('journal-1');
		expect(onFailed).not.toHaveBeenCalled();
		expect(onSettled).toHaveBeenCalledTimes(1);
		expect(order).toEqual(['journal', 'settled']);
	});

	it('a Viewer (no journal anywhere) fails', async () => {
		cached.mockResolvedValue(null);
		me.mockResolvedValue(person());
		journals.mockResolvedValue([journal({ journaler_person_id: 'someone-else' })]);
		const onJournal = vi.fn();
		const onFailed = vi.fn();
		const onSettled = vi.fn();

		await openOwnJournal({ onJournal, onFailed, onSettled });

		expect(onFailed).toHaveBeenCalledTimes(1);
		expect(onJournal).not.toHaveBeenCalled();
		expect(onSettled).toHaveBeenCalledTimes(1);
	});

	it('a network rejection fails without throwing', async () => {
		cached.mockResolvedValue(null);
		me.mockResolvedValue(person());
		journals.mockRejectedValue(new Error('offline'));
		const onFailed = vi.fn();
		const onSettled = vi.fn();

		await expect(
			openOwnJournal({ onJournal: vi.fn(), onFailed, onSettled })
		).resolves.toBeUndefined();

		expect(onFailed).toHaveBeenCalledTimes(1);
		expect(onSettled).toHaveBeenCalledTimes(1);
	});

	it('a rejecting onJournal counts as failure', async () => {
		cached.mockResolvedValue(auth({ journal_id: 'journal-1' }));
		const onFailed = vi.fn();
		const onSettled = vi.fn();

		await expect(
			openOwnJournal({
				onJournal: () => Promise.reject(new Error('refresh failed')),
				onFailed,
				onSettled
			})
		).resolves.toBeUndefined();

		expect(onFailed).toHaveBeenCalledTimes(1);
		expect(onSettled).toHaveBeenCalledTimes(1);
	});

	it('onSettled is optional', async () => {
		cached.mockResolvedValue(auth({ journal_id: 'journal-1' }));

		await expect(
			openOwnJournal({ onJournal: vi.fn(), onFailed: vi.fn() })
		).resolves.toBeUndefined();
	});
});
