import type { AuthStatus } from '$lib/api/auth';

export type BootRoute = { kind: 'stay' } | { kind: 'redirect'; to: '/setup' | '/login' };

/**
 * Where an arriving browser belongs, given the server's auth status and the URL it asked
 * for. Pure on purpose: `+layout.svelte` does the navigation, this decides it.
 */
export function decideBootRoute(status: AuthStatus, pathname: string): BootRoute {
	// A claim link has to work on a fresh instance, on a set-up one, and for someone who is
	// already signed in — so /join is never redirected away from, whatever the state.
	if (pathname.startsWith('/join')) return { kind: 'stay' };

	if (status.signed_in) return { kind: 'stay' };

	if (!status.setup_complete) {
		return pathname === '/setup' ? { kind: 'stay' } : { kind: 'redirect', to: '/setup' };
	}

	// Set up but signed out: the login screen is the only place to be, including when the
	// browser is sitting on a now-stale /setup.
	return pathname === '/login' ? { kind: 'stay' } : { kind: 'redirect', to: '/login' };
}
