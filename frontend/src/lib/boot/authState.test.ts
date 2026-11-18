import { beforeEach, describe, expect, it } from 'vitest';
import { authState } from '#lib/boot/authState.svelte.ts';
import type { CachedAuth } from '#lib/sync/session.ts';

/**
 * Pins the `$state.raw` decision documented on `authState.svelte.ts` directly, rather than only
 * through the `DataCloneError` symptom it prevents (`identity.test.ts` covers that indirectly).
 * If this is ever "simplified" back to a plain `$state`, `current` would return a deep-proxied
 * wrapper instead of the object handed to `set()`, and this test fails immediately rather than
 * waiting for a Dexie write to surface the regression.
 */

function auth(overrides: Partial<CachedAuth> = {}): CachedAuth {
	return {
		status: { setup_complete: true, signed_in: true },
		person_id: 'mary',
		journal_id: 'j-mary',
		is_steward: false,
		display_name: 'Mary',
		has_grants: false,
		default_surface: null,
		...overrides
	};
}

beforeEach(() => {
	authState.set(null);
});

describe('authState', () => {
	it('starts null before anything publishes', () => {
		expect(authState.current).toBeNull();
	});

	it('returns exactly the object passed to set(), not a reactive wrapper around it', () => {
		const value = auth();

		authState.set(value);

		// `===`, not `toEqual` — a plain (non-raw) `$state` would return a Proxy that is
		// structurally equal but referentially distinct, and `structuredClone` (what
		// `rememberAuth`'s IndexedDB write effectively performs) throws on a Proxy.
		expect(authState.current).toBe(value);
		expect(() => structuredClone(authState.current)).not.toThrow();
	});

	it('replaces the whole object on a second set(), never merges with the previous one', () => {
		authState.set(auth({ has_grants: false, journal_id: null }));
		const second = auth({ has_grants: true, journal_id: 'j-new' });

		authState.set(second);

		expect(authState.current).toBe(second);
		expect(authState.current?.journal_id).toBe('j-new');
	});

	it('accepts null to clear a previously published value', () => {
		authState.set(auth());

		authState.set(null);

		expect(authState.current).toBeNull();
	});
});
