import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { Person } from '#lib/api/auth.ts';
import { fetchMe } from '#lib/api/auth.ts';
import { ApiError } from '#lib/api/client.ts';
import { listJournals } from '#lib/api/journals.ts';
import { authState } from '#lib/boot/authState.svelte.ts';
import { identity, refreshIdentity, resetIdentityRefresh } from '#lib/boot/identity.ts';
import { db } from '#lib/sync/db.ts';
import { rememberAuth, type CachedAuth } from '#lib/sync/session.ts';
import { makeJournal } from '#lib/sync/test-helpers.ts';

/**
 * `identity()` and `refreshIdentity()` are the only place `authState` is written, so these pin
 * the publish/refresh contract directly rather than through a mounted shell — the shell specs
 * (`journalerShell.svelte.test.ts`, `viewerShell.svelte.test.ts`) cover the derived-facts side.
 *
 * Real Dexie (`#lib/sync/db`), same as the shell specs — `identity()`'s network-down branch
 * falls back to `readAuth`, which only means something against a real mirror.
 */

vi.mock('#lib/api/auth.ts', () => ({ fetchMe: vi.fn() }));
vi.mock('#lib/api/journals.ts', () => ({ listJournals: vi.fn() }));

const STATUS = { setup_complete: true, signed_in: true };

function person(overrides: Partial<Person> = {}): Person {
	return {
		id: 'mary',
		display_name: 'Mary',
		is_steward: false,
		email: null,
		phone: null,
		default_surface: null,
		...overrides
	};
}

beforeEach(async () => {
	vi.clearAllMocks();
	resetIdentityRefresh();
	authState.set(null);
	await db.meta.clear();
});

describe('identity', () => {
	it('publishes the facts it fetched', async () => {
		vi.mocked(fetchMe).mockResolvedValue(person());
		vi.mocked(listJournals).mockResolvedValue([
			makeJournal({ id: 'j-mary', journaler_person_id: 'mary' })
		]);

		await identity(STATUS);

		expect(authState.current?.journal_id).toBe('j-mary');
		expect(authState.current?.has_grants).toBe(false);
	});

	it('publishes the cached answer when the network is gone', async () => {
		const cached: CachedAuth = {
			status: STATUS,
			person_id: 'mary',
			journal_id: 'j-mary',
			is_steward: false,
			display_name: 'Mary',
			has_grants: false,
			default_surface: null
		};
		await rememberAuth(db, cached);
		vi.mocked(fetchMe).mockRejectedValue(new ApiError(0, 'offline'));
		vi.mocked(listJournals).mockResolvedValue([]);

		const result = await identity(STATUS);

		expect(result).toEqual(cached);
		expect(authState.current).toEqual(cached);
	});

	it('rethrows a 401', async () => {
		vi.mocked(fetchMe).mockRejectedValue(new ApiError(401, 'nope'));
		vi.mocked(listJournals).mockResolvedValue([]);

		await expect(identity(STATUS)).rejects.toThrow('nope');
		expect(authState.current).toBeNull();
	});

	it('reports has_grants with no journal_id for a reader with no journal of their own', async () => {
		// Combination boundary: foreign journals only, own journal absent — the mirror image of
		// "publishes the facts it fetched" above, which covers own-only.
		vi.mocked(fetchMe).mockResolvedValue(person({ id: 'ruth' }));
		vi.mocked(listJournals).mockResolvedValue([
			makeJournal({ id: 'j-mary', journaler_person_id: 'mary' })
		]);

		await identity(STATUS);

		expect(authState.current?.journal_id).toBeNull();
		expect(authState.current?.has_grants).toBe(true);
	});

	it('reports both an own journal_id and has_grants for someone who writes and reads', async () => {
		// Combination boundary: own journal plus at least one foreign journal.
		vi.mocked(fetchMe).mockResolvedValue(person());
		vi.mocked(listJournals).mockResolvedValue([
			makeJournal({ id: 'j-mary', journaler_person_id: 'mary' }),
			makeJournal({ id: 'j-alan', journaler_person_id: 'alan' })
		]);

		await identity(STATUS);

		expect(authState.current?.journal_id).toBe('j-mary');
		expect(authState.current?.has_grants).toBe(true);
	});

	it('reports neither an own journal nor grants when the journal list is empty', async () => {
		// Combination boundary: the empty-list floor — no own journal, no grants at all.
		vi.mocked(fetchMe).mockResolvedValue(person());
		vi.mocked(listJournals).mockResolvedValue([]);

		await identity(STATUS);

		expect(authState.current?.journal_id).toBeNull();
		expect(authState.current?.has_grants).toBe(false);
	});

	it('wipes the mirror when a refresh discovers the device now belongs to someone else', async () => {
		// `adoptIdentity` runs inside `identity()` on every call, refresh included — not just
		// boot. Pin that a mid-session identity swap (a shared family iPad signing in as a
		// different person) still clears the previous person's rows rather than leaving them
		// legible to the new one (handoff risk area 3: "adoptIdentity ordering").
		await rememberAuth(db, {
			status: STATUS,
			person_id: 'mary',
			journal_id: 'j-mary',
			is_steward: false,
			display_name: 'Mary',
			has_grants: false,
			default_surface: null
		});
		await db.entries.put({
			id: 'e-marys',
			journal_id: 'j-mary',
			title: null,
			body: "Mary's private draft",
			status: 'draft',
			visibility: 'standing',
			occurred_precision: 'unknown',
			occurred_start: null,
			occurred_end: null,
			era_label: null,
			answered_prompt_id: null,
			answered_prompt_text: null,
			conflict_of_entry_id: null,
			attachments: [],
			created_at: '2026-01-01T00:00:00Z',
			updated_at: '2026-01-01T00:00:00Z',
			deleted_at: null,
			rev: 1,
			is_deleted: 0,
			is_conflict: 0
		});
		vi.mocked(fetchMe).mockResolvedValue(person({ id: 'ruth', display_name: 'Ruth' }));
		vi.mocked(listJournals).mockResolvedValue([]);

		await identity(STATUS);

		expect(authState.current?.person_id).toBe('ruth');
		await expect(db.entries.get('e-marys')).resolves.toBeUndefined();
	});
});

describe('refreshIdentity', () => {
	it('does nothing before boot', async () => {
		const result = await refreshIdentity();

		expect(result).toBeNull();
		expect(fetchMe).not.toHaveBeenCalled();
	});

	it('skips inside the throttle window', async () => {
		vi.mocked(fetchMe).mockResolvedValue(person());
		vi.mocked(listJournals).mockResolvedValue([]);
		await identity(STATUS);
		vi.mocked(fetchMe).mockClear();

		const t = 1_000_000;
		await refreshIdentity(t);
		await refreshIdentity(t + 59_000);

		expect(fetchMe).toHaveBeenCalledTimes(1);
	});

	it('refreshes past the throttle window', async () => {
		vi.mocked(fetchMe).mockResolvedValue(person());
		vi.mocked(listJournals).mockResolvedValue([]);
		await identity(STATUS);
		vi.mocked(fetchMe).mockClear();

		const t = 1_000_000;
		await refreshIdentity(t);
		await refreshIdentity(t + 61_000);

		expect(fetchMe).toHaveBeenCalledTimes(2);
	});

	it('is single-flight', async () => {
		vi.mocked(fetchMe).mockResolvedValue(person());
		vi.mocked(listJournals).mockResolvedValue([]);
		await identity(STATUS);
		vi.mocked(fetchMe).mockClear();

		let resolveFetch: (value: Person) => void = () => {};
		vi.mocked(fetchMe).mockReturnValueOnce(
			new Promise<Person>((resolve) => {
				resolveFetch = resolve;
			})
		);

		const t = 2_000_000;
		const first = refreshIdentity(t);
		const second = refreshIdentity(t);
		resolveFetch(person());
		const [a, b] = await Promise.all([first, second]);

		expect(fetchMe).toHaveBeenCalledTimes(1);
		expect(a).toEqual(b);
	});

	it('keeps the known facts when the refresh fails', async () => {
		vi.mocked(fetchMe).mockResolvedValue(person());
		vi.mocked(listJournals).mockResolvedValue([
			makeJournal({ id: 'j-mary', journaler_person_id: 'mary' })
		]);
		await identity(STATUS);
		const known = authState.current;
		vi.mocked(fetchMe).mockClear();
		vi.mocked(fetchMe).mockRejectedValueOnce(new ApiError(401, 'nope'));

		const result = await refreshIdentity(1_000_000);

		expect(result).toEqual(known);
		expect(authState.current).toEqual(known);
	});

	it('publishes a newly granted journal', async () => {
		vi.mocked(fetchMe).mockResolvedValue(person());
		vi.mocked(listJournals).mockResolvedValue([]);
		await identity(STATUS);
		expect(authState.current?.journal_id).toBeNull();

		vi.mocked(listJournals).mockResolvedValue([
			makeJournal({ id: 'j-mary', journaler_person_id: 'mary' })
		]);

		await refreshIdentity(1_000_000);

		expect(authState.current?.journal_id).toBe('j-mary');
	});

	it('refreshes exactly at the 60s boundary — the check is strict-less-than, not less-or-equal', async () => {
		vi.mocked(fetchMe).mockResolvedValue(person());
		vi.mocked(listJournals).mockResolvedValue([]);
		await identity(STATUS);
		vi.mocked(fetchMe).mockClear();

		const t = 1_000_000;
		await refreshIdentity(t);
		// Exactly REFRESH_INTERVAL_MS later: `now - lastRefreshedAt < 60_000` is false at the
		// boundary itself, so this must refresh rather than skip.
		await refreshIdentity(t + 60_000);

		expect(fetchMe).toHaveBeenCalledTimes(2);
	});

	it('does not refresh when the clock moves backwards', async () => {
		vi.mocked(fetchMe).mockResolvedValue(person());
		vi.mocked(listJournals).mockResolvedValue([]);
		await identity(STATUS);
		vi.mocked(fetchMe).mockClear();

		const t = 5_000_000;
		await refreshIdentity(t);
		// `now` earlier than `lastRefreshedAt` (e.g. an NTP correction or a device clock reset)
		// makes `now - lastRefreshedAt` negative, which is still `< 60_000` — must skip, not throw
		// and not treat the negative delta as "past the window".
		const result = await refreshIdentity(t - 1_000);

		expect(fetchMe).toHaveBeenCalledTimes(1);
		expect(result).toEqual(authState.current);
	});

	it('keeps consuming the throttle window after a failed refresh — an immediate retry is still skipped', async () => {
		// `lastRefreshedAt` is set *before* the fetch resolves (handoff risk area 1), so a
		// failing refresh still consumes the 60s window. A caller retrying right away must not
		// get a second network call — it gets the same stale-but-known facts back until the
		// window reopens.
		vi.mocked(fetchMe).mockResolvedValue(person());
		vi.mocked(listJournals).mockResolvedValue([]);
		await identity(STATUS);
		const known = authState.current;
		vi.mocked(fetchMe).mockClear();
		vi.mocked(fetchMe).mockRejectedValueOnce(new ApiError(401, 'nope'));

		const t = 6_000_000;
		const failed = await refreshIdentity(t);
		expect(failed).toEqual(known);

		vi.mocked(fetchMe).mockResolvedValue(person({ display_name: 'Should not be seen yet' }));
		const retried = await refreshIdentity(t + 1);

		expect(fetchMe).toHaveBeenCalledTimes(1);
		expect(retried).toEqual(known);
		expect(authState.current).toEqual(known);
	});

	it('swallows a non-ApiError thrown while identity() runs, leaving known facts untouched', async () => {
		// The exact shape of the bug documented in `authState.svelte.ts`'s docstring: any
		// non-`ApiError` thrown inside `identity()` — a `DataCloneError` from Dexie above all —
		// is indistinguishable here from a network hiccup and disappears silently. This pins
		// that the silence is total: it does not leak, crash the caller, or corrupt `authState`.
		vi.mocked(fetchMe).mockResolvedValue(person());
		vi.mocked(listJournals).mockResolvedValue([
			makeJournal({ id: 'j-mary', journaler_person_id: 'mary' })
		]);
		await identity(STATUS);
		const known = authState.current;
		vi.mocked(fetchMe).mockClear();
		vi.mocked(listJournals).mockRejectedValueOnce(new TypeError('could not be cloned'));

		const result = await refreshIdentity(9_000_000);

		expect(result).toEqual(known);
		expect(authState.current).toEqual(known);
	});
});
