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

/** The only two things about a person that decide where they land. */
export interface LandingFacts {
	is_steward: boolean;
	has_own_journal: boolean;
}

/**
 * Where a signed-in person belongs. Pure, like `decideBootRoute` — `+layout.svelte` does the
 * navigating.
 *
 * A Steward goes to admin even if they also write a journal: administering is why they
 * signed in, and they reach their own journal from there. Someone who writes a journal gets
 * the Journaler shell. Everyone else — a Viewer, whose screens land in phase 8 — stays on
 * the root page rather than being bounced somewhere that does not exist yet.
 *
 * Stated over `LandingFacts` rather than over `Person` + `Journal[]` because the offline boot
 * path has only the two flags: the persisted session (`$lib/sync/session`) caches exactly
 * these, never the full rows.
 */
export function landingRouteFor(facts: LandingFacts): LandingRoute {
	if (facts.is_steward) return '/admin';
	return facts.has_own_journal ? '/home' : '/';
}

export function decideLandingRoute(person: Person, journals: Journal[]): LandingRoute {
	return landingRouteFor({
		is_steward: person.is_steward,
		has_own_journal: journals.some((journal) => journal.journaler_person_id === person.id)
	});
}
