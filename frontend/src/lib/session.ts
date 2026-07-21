import type { AuthStatus, Person } from '$lib/api/auth';
import type { Journal } from '$lib/api/journals';

export type BootRoute = { kind: 'stay' } | { kind: 'redirect'; to: '/setup' | '/login' };

export type LandingRoute = '/admin' | '/home' | '/';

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

/**
 * Where a signed-in person belongs. Pure, like `decideBootRoute` — `+layout.svelte` does the
 * navigating.
 *
 * A Steward goes to admin even if they also write a journal: administering is why they
 * signed in, and they reach their own journal from there. Someone who writes a journal gets
 * the Journaler shell. Everyone else — a Viewer, whose screens land in phase 8 — stays on
 * the root page rather than being bounced somewhere that does not exist yet.
 */
export function decideLandingRoute(person: Person, journals: Journal[]): LandingRoute {
	if (person.is_steward) return '/admin';
	if (journals.some((journal) => journal.journaler_person_id === person.id)) return '/home';
	return '/';
}
