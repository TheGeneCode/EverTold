import { describe, expect, it } from 'vitest';
import {
	decideBootRoute,
	decideLandingRoute,
	LANDING_ROUTE_ID,
	landingRouteFor,
	SURFACE_ROUTES
} from '#lib/session.ts';
import { fakeResolve } from '#lib/testing/appPaths.ts';
import type { AuthStatus, Person } from '#lib/api/auth.ts';
import type { Journal } from '#lib/api/journals.ts';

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
		default_surface: null,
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

	it('sends a set-up instance to /needs-link, not /login (phase 7: only a Steward types a password)', () => {
		expect(decideBootRoute(status(true, false), '/')).toEqual({
			kind: 'redirect',
			to: '/needs-link'
		});
	});

	it('does not loop on /login', () => {
		expect(decideBootRoute(status(true, false), '/login')).toEqual({ kind: 'stay' });
	});

	it('does not loop on /setup before setup is complete', () => {
		expect(decideBootRoute(status(false, false), '/setup')).toEqual({ kind: 'stay' });
	});

	it('redirects away from a stale /setup once a Steward exists — /setup is deliberately not a public path (see auth.spec.ts)', () => {
		expect(decideBootRoute(status(true, false), '/setup')).toEqual({
			kind: 'redirect',
			to: '/needs-link'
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

	it('sends an empty-string pathname on a set-up instance to /needs-link', () => {
		expect(decideBootRoute(status(true, false), '')).toEqual({
			kind: 'redirect',
			to: '/needs-link'
		});
	});

	it('redirects /setup/ (trailing slash) to /setup: the exact-match check does not treat them the same', () => {
		expect(decideBootRoute(status(false, false), '/setup/')).toEqual({
			kind: 'redirect',
			to: '/setup'
		});
	});

	it('/login/ (trailing slash) stays: PUBLIC_PATHS matches on a startsWith, unlike the pre-setup exact-match check above', () => {
		expect(decideBootRoute(status(true, false), '/login/')).toEqual({ kind: 'stay' });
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

describe('decideBootRoute — phase 7: a signed-out deep link has somewhere kind to land', () => {
	it('sends a signed-out deep link to /needs-link', () => {
		expect(decideBootRoute(status(true, false), '/write?prompt=x')).toEqual({
			kind: 'redirect',
			to: '/needs-link'
		});
	});

	it('signed-out /about-evertold stays (AGPL source offer)', () => {
		expect(decideBootRoute(status(true, false), '/about-evertold')).toEqual({ kind: 'stay' });
	});

	it('signed-out /needs-link stays', () => {
		expect(decideBootRoute(status(true, false), '/needs-link')).toEqual({ kind: 'stay' });
	});

	it('signed-out /unsubscribe stays, with no session at all', () => {
		expect(decideBootRoute(status(true, false), '/unsubscribe')).toEqual({ kind: 'stay' });
	});

	it('unfinished setup still wins over /needs-link', () => {
		expect(decideBootRoute(status(false, false), '/write?prompt=x')).toEqual({
			kind: 'redirect',
			to: '/setup'
		});
	});

	it('does not bounce a fresh, signed-out load of /reset-password#token to /needs-link — the emailed link must open the reset form, not the "ask your Steward" screen', () => {
		expect(decideBootRoute(status(true, false), '/reset-password')).toEqual({ kind: 'stay' });
	});

	it('does not bounce a fresh, signed-out load of /forgot-password to /needs-link', () => {
		expect(decideBootRoute(status(true, false), '/forgot-password')).toEqual({ kind: 'stay' });
	});
});

describe('decideBootRoute — PUBLIC_PATHS boundary shapes (phase 7)', () => {
	it('does not match on case: /Unsubscribe falls through to /needs-link', () => {
		expect(decideBootRoute(status(true, false), '/Unsubscribe')).toEqual({
			kind: 'redirect',
			to: '/needs-link'
		});
	});

	it('does not match on case: /NEEDS-LINK falls through to /needs-link', () => {
		expect(decideBootRoute(status(true, false), '/NEEDS-LINK')).toEqual({
			kind: 'redirect',
			to: '/needs-link'
		});
	});

	it('does not match on case: /Login falls through to /needs-link', () => {
		expect(decideBootRoute(status(true, false), '/Login')).toEqual({
			kind: 'redirect',
			to: '/needs-link'
		});
	});

	it('does NOT treat /unsubscribeSomething as a match — unlike /join, PUBLIC_PATHS requires an exact segment boundary', () => {
		expect(decideBootRoute(status(true, false), '/unsubscribeSomething')).toEqual({
			kind: 'redirect',
			to: '/needs-link'
		});
	});

	it('does NOT treat /needs-linked as a match, same guarded-boundary reasoning', () => {
		expect(decideBootRoute(status(true, false), '/needs-linked')).toEqual({
			kind: 'redirect',
			to: '/needs-link'
		});
	});

	it('does treat /unsubscribe/extra as a match — the startsWith check requires the boundary slash, not zero slashes', () => {
		expect(decideBootRoute(status(true, false), '/unsubscribe/extra')).toEqual({ kind: 'stay' });
	});

	it('does not match a bare prefix with no leading slash', () => {
		expect(decideBootRoute(status(true, false), 'unsubscribe')).toEqual({
			kind: 'redirect',
			to: '/needs-link'
		});
	});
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

	it("passes the person's surface through", () => {
		const steward = person({ id: 's1', is_steward: true, default_surface: 'journal' });
		expect(decideLandingRoute(steward, [journal({ journaler_person_id: 's1' })])).toBe('/home');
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

describe('landingRouteFor — the default_surface override', () => {
	it('single-role people are unaffected by the override field', () => {
		expect(landingRouteFor({ is_steward: true, has_own_journal: false, has_grants: false })).toBe(
			'/admin'
		);
	});

	it('an omitted default_surface falls through to the cascade', () => {
		expect(landingRouteFor({ is_steward: false, has_own_journal: true, has_grants: false })).toBe(
			'/home'
		);
	});

	it('a null default_surface falls through to the cascade (the historical answer)', () => {
		expect(
			landingRouteFor({
				is_steward: true,
				has_own_journal: true,
				has_grants: false,
				default_surface: null
			})
		).toBe('/admin');
	});

	it('a Steward who writes can be sent to their journal', () => {
		expect(
			landingRouteFor({
				is_steward: true,
				has_own_journal: true,
				has_grants: false,
				default_surface: 'journal'
			})
		).toBe('/home');
	});

	it('a Journaler who reads can be sent to the feed', () => {
		expect(
			landingRouteFor({
				is_steward: false,
				has_own_journal: true,
				has_grants: true,
				default_surface: 'feed'
			})
		).toBe('/feed');
	});

	it('an unreachable surface falls back rather than stranding — the redirect-loop case', () => {
		expect(
			landingRouteFor({
				is_steward: false,
				has_own_journal: true,
				has_grants: false,
				default_surface: 'feed'
			})
		).toBe('/home');
	});

	it('an unreachable admin surface falls back', () => {
		expect(
			landingRouteFor({
				is_steward: false,
				has_own_journal: true,
				has_grants: false,
				default_surface: 'admin'
			})
		).toBe('/home');
	});

	it('an override cannot rescue somebody with nothing', () => {
		expect(
			landingRouteFor({
				is_steward: false,
				has_own_journal: false,
				has_grants: false,
				default_surface: 'journal'
			})
		).toBe('/');
	});
});

describe('landingRouteFor — the claim-link intent', () => {
	it('a viewer invite lands a Steward on the feed', () => {
		expect(
			landingRouteFor({ is_steward: true, has_own_journal: false, has_grants: true }, 'feed')
		).toBe('/feed');
	});

	it('a journaler claim lands a Steward on their own journal', () => {
		expect(
			landingRouteFor({ is_steward: true, has_own_journal: true, has_grants: false }, 'journal')
		).toBe('/home');
	});

	it("an intent outranks the family's stored surface", () => {
		expect(
			landingRouteFor(
				{
					is_steward: true,
					has_own_journal: true,
					has_grants: true,
					default_surface: 'admin'
				},
				'feed'
			)
		).toBe('/feed');
	});

	it('an intent for a surface they cannot reach falls through to the cascade', () => {
		expect(
			landingRouteFor({ is_steward: true, has_own_journal: false, has_grants: false }, 'feed')
		).toBe('/admin');
	});

	it('an unreachable intent still yields to a reachable stored surface', () => {
		expect(
			landingRouteFor(
				{
					is_steward: true,
					has_own_journal: true,
					has_grants: false,
					default_surface: 'journal'
				},
				'feed'
			)
		).toBe('/home');
	});

	it('no intent leaves every existing landing unchanged', () => {
		const cases = [
			{ is_steward: false, has_own_journal: false, has_grants: true },
			{ is_steward: false, has_own_journal: true, has_grants: true },
			{ is_steward: false, has_own_journal: false, has_grants: false },
			{ is_steward: true, has_own_journal: true, has_grants: true },
			{ is_steward: true, has_own_journal: false, has_grants: true }
		];
		for (const facts of cases) {
			expect(landingRouteFor(facts, null)).toBe(landingRouteFor(facts));
		}
	});
});

describe('LANDING_ROUTE_ID', () => {
	it('resolves every landing route id back to its own pathname', () => {
		for (const [pathname, id] of Object.entries(LANDING_ROUTE_ID)) {
			expect(fakeResolve(id)).toBe(pathname);
		}
	});

	it('covers every landing route', () => {
		const surfaces = Object.values(SURFACE_ROUTES).map((r) => r.route);
		expect(Object.keys(LANDING_ROUTE_ID).sort()).toEqual([...surfaces, '/'].sort());
	});
});
