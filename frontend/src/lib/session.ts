import type { AuthStatus, Person } from '#lib/api/auth.ts';
import type { Journal } from '#lib/api/journals.ts';
import type { RouteId } from '$app/types';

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
const PUBLIC_PATHS = [
	'/join',
	'/unsubscribe',
	'/needs-link',
	'/login',
	'/forgot-password',
	'/reset-password',
	// AGPL §13: a signed-out visitor is a network user too, so the source offer must be reachable.
	'/about-evertold'
] as const;

export type LandingRoute = '/admin' | '/home' | '/feed' | '/';

/**
 * The SvelteKit route id behind each landing pathname — what `resolve()` takes. The two differ
 * only for routes inside a `(group)`. Kept beside `LandingRoute` rather than replacing it: the
 * pathname is what the rest of the app compares URLs against.
 */
export const LANDING_ROUTE_ID = {
	'/admin': '/admin',
	'/home': '/(journaler)/home',
	'/feed': '/(viewer)/feed',
	'/': '/'
} as const satisfies Record<LandingRoute, RouteId>;

/** The three apps a person can hold. Named once here; `SURFACE_ROUTES` maps each to its
 *  route and to the fact that has to be true before it is a real destination. */
export type Surface = 'admin' | 'journal' | 'feed';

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

/** The facts that decide where a person lands. */
export interface LandingFacts {
	is_steward: boolean;
	has_own_journal: boolean;
	/** Can they read somebody else's journal? A Viewer's whole app hangs off this. */
	has_grants: boolean;
	/**
	 * Which app this person's family chose for them, when they hold more than one role.
	 * `null` or `undefined` means "work it out" — and so does a value they can no longer
	 * reach. Optional so a caller that has not been migrated yet still type-checks.
	 */
	default_surface?: Surface | null;
}

/** Which fact has to be true for a stored surface to be a real destination. */
export const SURFACE_ROUTES: Record<
	Surface,
	{ route: LandingRoute; reachable: (facts: LandingFacts) => boolean }
> = {
	admin: { route: '/admin', reachable: (facts) => facts.is_steward },
	journal: { route: '/home', reachable: (facts) => facts.has_own_journal },
	feed: { route: '/feed', reachable: (facts) => facts.has_grants }
};

/**
 * Where a signed-in person belongs. Pure, like `decideBootRoute` — `+layout.svelte` does the
 * navigating.
 *
 * A person who holds one role has exactly one answer, and the cascade below is it: a Steward
 * administers, a writer writes, a reader reads.
 *
 * A person who holds more than one is the whole of `plans/complete/15 - multi-role-people/`,
 * and for them the family's stored choice wins — but only over a destination they can
 * *actually reach*. That `reachable` check is not defensive tidiness:
 * `shell/guard.ts::applyDecision` calls this same function to decide where to send somebody
 * who does not belong on the shell they
 * opened, so a surface they have lost access to would send them to a shell that bounces them
 * straight back here, which bounces them straight back there. An override reorders legitimate
 * destinations; it never invents one.
 *
 * Stated over `LandingFacts` rather than over `Person` + `Journal[]` because the offline boot
 * path has only the flags: the persisted session (`#lib/sync/session.ts`) caches exactly these,
 * never the full rows.
 *
 * `intent` is what a single claim link was *for*, and it outranks `default_surface` for that
 * one landing only. A viewer invite link handed to a Steward has to open the journal it
 * invited them to, not the admin screen their standing preference names — the greeting on
 * `/join` has already told them that is where they are going. It is a parameter rather than a
 * field on `LandingFacts` on purpose: `shell/guard.ts::applyDecision` passes `LandingFacts` on
 * *every* navigation, and an intent living in there would steer ordinary guard redirects long
 * after the link that produced it was spent.
 */
export function landingRouteFor(facts: LandingFacts, intent?: Surface | null): LandingRoute {
	// Intent first, then the family's stored choice, then the cascade — and each is put through
	// the same `reachable` gate, checked as its own tier rather than folded into one "preferred"
	// slot: an intent naming a surface they cannot reach must yield to a *reachable*
	// `default_surface`, not skip straight past it to the cascade.
	if (intent && SURFACE_ROUTES[intent].reachable(facts)) return SURFACE_ROUTES[intent].route;

	const chosen = facts.default_surface ? SURFACE_ROUTES[facts.default_surface] : undefined;
	if (chosen !== undefined && chosen.reachable(facts)) return chosen.route;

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
		has_grants: journals.some((journal) => journal.journaler_person_id !== person.id),
		default_surface: person.default_surface
	});
}
