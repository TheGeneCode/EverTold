import { describe, expect, it } from 'vitest';
import { decideBootRoute } from '$lib/session';
import type { AuthStatus } from '$lib/api/auth';

function status(setup_complete: boolean, signed_in: boolean): AuthStatus {
	return { setup_complete, signed_in };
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
