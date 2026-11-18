import {
	SURFACE_ROUTES,
	type LandingFacts,
	type LandingRoute,
	type Surface
} from '#lib/session.ts';

/** One offer in the switcher: where it goes, and which surface it is. */
export interface SurfaceLink {
	surface: Surface;
	route: LandingRoute;
}

/**
 * Fixed order, so the switcher never reorders itself between screens (UX-PRINCIPLES §10). It
 * reads outward from the person: their own writing first, then what they read, then what they
 * look after.
 */
const ORDER: readonly Surface[] = ['journal', 'feed', 'admin'];

/**
 * The surfaces this person can actually reach, other than the one they are on.
 *
 * Reachability is `SURFACE_ROUTES`'s own `reachable` predicate — the same one that decides
 * whether a stored `default_surface` is a real destination, and the same one behind the shell
 * guards' answer. One table: a switcher that offered a shell whose guard bounces the person
 * straight back would be the redirect loop `session.ts` already warns about, arrived at from
 * the other direction.
 *
 * `omit` names surfaces the calling shell already reaches by another route — the Journaler's
 * Family bottom tab is the only one today. Two controls to the same place in one viewport is
 * clutter (§19), and the tab is the elder-facing one, so the header yields to it.
 */
export function otherSurfaces(
	current: Surface,
	facts: LandingFacts,
	omit: readonly Surface[] = []
): SurfaceLink[] {
	return ORDER.filter(
		(surface) =>
			surface !== current && !omit.includes(surface) && SURFACE_ROUTES[surface].reachable(facts)
	).map((surface) => ({ surface, route: SURFACE_ROUTES[surface].route }));
}

/**
 * `LandingFacts` from a cached session, or `null` when we do not yet know who this is.
 *
 * Kept here rather than at each call site because all three shells need the same three-field
 * projection, and `CachedAuth.journal_id` → `has_own_journal` is exactly the conversion that
 * was hand-written in four places before this.
 */
export function factsFrom(
	auth: { is_steward: boolean; journal_id: string | null; has_grants: boolean } | null
): LandingFacts | null {
	if (auth === null) return null;
	return {
		is_steward: auth.is_steward,
		has_own_journal: auth.journal_id !== null,
		has_grants: auth.has_grants
	};
}
