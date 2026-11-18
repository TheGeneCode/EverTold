import { goto } from '$app/navigation';
import { resolve } from '$app/paths';
import { fetchMe } from '#lib/api/auth.ts';
import { listJournals } from '#lib/api/journals.ts';
import { LANDING_ROUTE_ID, landingRouteFor, type LandingFacts } from '#lib/session.ts';
import { db } from '#lib/sync/db.ts';
import { readAuth } from '#lib/sync/session.ts';

/**
 * Confirms the signed-in person actually belongs on the calling shell, redirecting them to
 * where they do belong otherwise. Shared by all three shells (`admin`, `(journaler)`,
 * `(viewer)`) — a stale bookmark, browser back/forward, or a pasted URL must never let a
 * mismatched person see another's shell, even for a frame (BACKLOG.md #1, originally fixed
 * only for `/admin`).
 *
 * `belongsHere` is checked against facts, not against `landingRouteFor`'s single primary
 * destination — someone can have both `has_own_journal` and `has_grants` (the Journaler shell's
 * "Family" tab and the Viewer shell's "back to my journal" link already assume this), and
 * `landingRouteFor` only ever names one of their two legitimate shells.
 *
 * Reads the cached session (`readAuth`) first rather than always asking the server: the root
 * `+layout.svelte` already runs `fetchMe()`/`listJournals()` on every boot and every claim
 * hand-off before any shell's children render (`identity()`, called from both `bootStatus` and
 * `routeAfterClaim`), and writes the answer here — so by the time a shell's guard runs, the
 * cache is not stale, it is simply where that same-boot answer already lives. Asking again on
 * every navigation would be a second full round trip for information already in hand, and on a
 * shared uvicorn process serving both the API and every SPA asset that duplicate cost is not
 * free (see `export-import.spec.ts`, which timed out against a version of this guard that
 * always re-fetched).
 *
 * A fresh fetch only happens when the cache is empty, which is the one real gap: `/login` hands
 * off to `/admin` via `adoptIdentity` alone, never through `/` and never through `identity()`,
 * so a Steward who has just signed in has no cached session yet.
 */
export async function guardShell(belongsHere: (facts: LandingFacts) => boolean): Promise<boolean> {
	const cached = await readAuth(db);
	if (cached !== null) {
		return applyDecision(belongsHere, {
			is_steward: cached.is_steward,
			has_own_journal: cached.journal_id !== null,
			has_grants: cached.has_grants,
			default_surface: cached.default_surface
		});
	}

	try {
		const [person, journals] = await Promise.all([fetchMe(), listJournals()]);
		return await applyDecision(belongsHere, {
			is_steward: person.is_steward,
			has_own_journal: journals.some((journal) => journal.journaler_person_id === person.id),
			has_grants: journals.some((journal) => journal.journaler_person_id !== person.id),
			default_surface: person.default_surface
		});
	} catch {
		// A genuine "no" (401) has nowhere safe to stay. A dropped connection has no cache to
		// fall back to either — the branch above already tried it — so there is nothing left to
		// trust.
		await goto(resolve('/login'), { replaceState: true });
		return false;
	}
}

async function applyDecision(
	belongsHere: (facts: LandingFacts) => boolean,
	facts: LandingFacts
): Promise<boolean> {
	if (belongsHere(facts)) return true;
	await goto(resolve(LANDING_ROUTE_ID[landingRouteFor(facts)]), { replaceState: true });
	return false;
}
