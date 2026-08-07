import type { AuthStatus, Person } from '$lib/api/auth';
import type { Journal } from '$lib/api/journals';

export type BootRoute =
	{ kind: 'stay' } | { kind: 'redirect'; to: '/setup' | '/login' | '/needs-link' };

/**
 * Paths that must render for a signed-out visitor once the instance is set up.
 *
 * `/setup` is deliberately absent: it is handled by the branch above this one, which redirects
 * *to* `/setup` only while `!status.setup_complete` and never lets a completed instance render
 * it again — "never a second chance to claim the instance" (see `auth.spec.ts`). Adding it here
 * would undo that guarantee for exactly the visitor it exists to stop: a stranger who found the
 * URL after a family already claimed the instance.
 */
const PUBLIC_PATHS = ['/join', '/unsubscribe', '/needs-link', '/login'] as const;

export type LandingRoute = '/admin' | '/home' | '/feed' | '/';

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

	// Set up but signed out. A Steward belongs on /login; anybody else got here by opening a
	// link in an email on a device whose session is gone, and a password screen is the one
	// thing an elder must never be shown (UX-PRINCIPLES §15). /needs-link explains and names
	// who to ask instead (§14: always a way out).
	if (PUBLIC_PATHS.some((path) => pathname === path || pathname.startsWith(`${path}/`))) {
		return { kind: 'stay' };
	}
	return { kind: 'redirect', to: '/needs-link' };
}

/** The only three things about a person that decide where they land. */
export interface LandingFacts {
	is_steward: boolean;
	has_own_journal: boolean;
	/** Can they read somebody else's journal? A Viewer's whole app hangs off this. */
	has_grants: boolean;
}

/**
 * Where a signed-in person belongs. Pure, like `decideBootRoute` — `+layout.svelte` does the
 * navigating.
 *
 * A Steward goes to admin even if they also write a journal: administering is why they
 * signed in, and they reach their own journal from there. Someone who writes a journal gets
 * the Journaler shell — including someone who also reads a sibling's, because their own
 * writing is the thing they came back for. A Viewer gets the Viewer shell.
 *
 * Stated over `LandingFacts` rather than over `Person` + `Journal[]` because the offline boot
 * path has only the flags: the persisted session (`$lib/sync/session`) caches exactly
 * these, never the full rows.
 */
export function landingRouteFor(facts: LandingFacts): LandingRoute {
	if (facts.is_steward) return '/admin';
	if (facts.has_own_journal) return '/home';
	// `/` stays the answer for somebody with neither a journal nor a grant — a person a Steward
	// created but has not yet given anything to see. Sending them to an empty feed would look
	// broken; the root page at least explains itself.
	return facts.has_grants ? '/feed' : '/';
}

export function decideLandingRoute(person: Person, journals: Journal[]): LandingRoute {
	return landingRouteFor({
		is_steward: person.is_steward,
		has_own_journal: journals.some((journal) => journal.journaler_person_id === person.id),
		has_grants: journals.some((journal) => journal.journaler_person_id !== person.id)
	});
}
