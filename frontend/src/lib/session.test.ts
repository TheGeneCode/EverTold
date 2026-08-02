import { describe, expect, it } from 'vitest';
import { decideBootRoute, decideLandingRoute, landingRouteFor } from '$lib/session';
import type { AuthStatus, Person } from '$lib/api/auth';
import type { Journal } from '$lib/api/journals';

function status(setup_complete: boolean, signed_in: boolean): AuthStatus {
	return { setup_complete, signed_in };
}

function person(overrides: Partial<Person> = {}): Person {
	return {
		id: 'p1',
		display_name: 'Grandma',
		is_steward: false,
		email: null,
		phone: null,
		...overrides
	};
}

function journal(overrides: Partial<Journal> = {}): Journal {
	return {
		id: 'j1',
		journaler_person_id: 'p1',
		journaler_display_name: 'Grandma',
		title: "Grandma's journal",
		default_audience_id: null,
		cadence: 'off',
		cadence_n: null,
		timezone: 'UTC',
		created_at: '2026-07-01T00:00:00Z',
		...overrides
	};
}

describe('decideBootRoute — /join is always allowed through', () => {
	it('keeps /join on a fresh instance', () => {
		expect(decideBootRoute(status(false, false), '/join')).toEqual({ kind: 'stay' });
	});

	it('keeps /join when already signed in', () => {
		expect(decideBootRoute(status(true, true), '/join')).toEqual({ kind: 'stay' });
	});

	it('keeps /join on a set-up instance with no session', () => {
		expect(decideBootRoute(status(true, false), '/join')).toEqual({ kind: 'stay' });
	});
});

describe('decideBootRoute — signed out', () => {
	it('sends a fresh instance to setup', () => {
		expect(decideBootRoute(status(false, false), '/')).toEqual({
			kind: 'redirect',
			to: '/setup'
		});
	});

	it('sends a set-up instance to login', () => {
		expect(decideBootRoute(status(true, false), '/')).toEqual({
			kind: 'redirect',
			to: '/login'
		});
	});

	it('does not loop on /login', () => {
		expect(decideBootRoute(status(true, false), '/login')).toEqual({ kind: 'stay' });
	});

	it('does not loop on /setup before setup is complete', () => {
		expect(decideBootRoute(status(false, false), '/setup')).toEqual({ kind: 'stay' });
	});

	it('redirects away from a stale /setup once a Steward exists', () => {
		expect(decideBootRoute(status(true, false), '/setup')).toEqual({
			kind: 'redirect',
			to: '/login'
		});
	});
});

describe('decideBootRoute — signed in', () => {
	it('leaves a signed-in person alone', () => {
		expect(decideBootRoute(status(true, true), '/admin')).toEqual({ kind: 'stay' });
	});

	it('leaves a signed-in person on /login alone rather than bouncing them', () => {
		expect(decideBootRoute(status(true, true), '/login')).toEqual({ kind: 'stay' });
	});
});

describe('decideBootRoute — /join is a startsWith match, not an exact one', () => {
	it('treats a trailing slash as still under /join', () => {
		expect(decideBootRoute(status(false, false), '/join/')).toEqual({ kind: 'stay' });
	});

	it('treats /joinsomething as a /join match too (substring risk, pinned not fixed)', () => {
		expect(decideBootRoute(status(false, false), '/joinsomething')).toEqual({ kind: 'stay' });
	});

	it('treats /joins as a /join match too', () => {
		expect(decideBootRoute(status(false, false), '/joins')).toEqual({ kind: 'stay' });
	});

	it('does not match on case: /Join falls through to the normal rules', () => {
		expect(decideBootRoute(status(false, false), '/Join')).toEqual({
			kind: 'redirect',
			to: '/setup'
		});
	});
});

describe('decideBootRoute — pathname edge shapes', () => {
	it('sends an empty-string pathname on a fresh instance to setup', () => {
		expect(decideBootRoute(status(false, false), '')).toEqual({
			kind: 'redirect',
			to: '/setup'
		});
	});

	it('sends an empty-string pathname on a set-up instance to login', () => {
		expect(decideBootRoute(status(true, false), '')).toEqual({
			kind: 'redirect',
			to: '/login'
		});
	});

	it('redirects /setup/ (trailing slash) to /setup: the exact-match check does not treat them the same', () => {
		expect(decideBootRoute(status(false, false), '/setup/')).toEqual({
			kind: 'redirect',
			to: '/setup'
		});
	});

	it('redirects /login/ (trailing slash) to /login for the same reason', () => {
		expect(decideBootRoute(status(true, false), '/login/')).toEqual({
			kind: 'redirect',
			to: '/login'
		});
	});
});

describe('decideBootRoute — signed_in=true overrides an incomplete setup on every pathname', () => {
	it.each(['/', '/setup', '/login', '/admin', '/anything'])(
		'stays on %s rather than bouncing to /setup',
		(pathname) => {
			expect(decideBootRoute(status(false, true), pathname)).toEqual({ kind: 'stay' });
		}
	);
});

describe('decideLandingRoute', () => {
	it('sends a Steward to admin', () => {
		expect(decideLandingRoute(person({ is_steward: true }), [])).toBe('/admin');
	});

	it('sends a Steward to admin even when they also write a journal', () => {
		const steward = person({ id: 's1', is_steward: true });
		expect(decideLandingRoute(steward, [journal({ journaler_person_id: 's1' })])).toBe('/admin');
	});

	it('sends a Journaler home when they own a journal', () => {
		expect(decideLandingRoute(person(), [journal({ journaler_person_id: 'p1' })])).toBe('/home');
	});

	it('sends a Viewer to their feed when the journal belongs to someone else', () => {
		expect(decideLandingRoute(person(), [journal({ journaler_person_id: 'other' })])).toBe('/feed');
	});

	it('leaves a person with no journals at root', () => {
		// A person a Steward created but has not yet given anything to see. An empty feed would
		// look broken; the root page at least explains itself.
		expect(decideLandingRoute(person(), [])).toBe('/');
	});
});

describe('landingRouteFor', () => {
	it('sends a viewer to /feed', () => {
		expect(landingRouteFor({ is_steward: false, has_own_journal: false, has_grants: true })).toBe(
			'/feed'
		);
	});

	it('sends a journaler who also views to /home', () => {
		// Their own writing is what they came back for; the sibling's journal is reachable from
		// inside the Journaler shell.
		expect(landingRouteFor({ is_steward: false, has_own_journal: true, has_grants: true })).toBe(
			'/home'
		);
	});

	it('leaves a person with nothing at /', () => {
		expect(landingRouteFor({ is_steward: false, has_own_journal: false, has_grants: false })).toBe(
			'/'
		);
	});

	it('lets a steward outrank everything', () => {
		expect(landingRouteFor({ is_steward: true, has_own_journal: true, has_grants: true })).toBe(
			'/admin'
		);
	});

	it('sends a steward who is only a viewer to admin too', () => {
		expect(landingRouteFor({ is_steward: true, has_own_journal: false, has_grants: true })).toBe(
			'/admin'
		);
	});
});
