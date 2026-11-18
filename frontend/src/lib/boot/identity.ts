import { fetchMe, type AuthStatus, type Person } from '#lib/api/auth.ts';
import { ApiError } from '#lib/api/client.ts';
import { listJournals, type Journal } from '#lib/api/journals.ts';
import { authState } from '#lib/boot/authState.svelte.ts';
import { db } from '#lib/sync/db.ts';
import { putJournals } from '#lib/sync/mirror.ts';
import { adoptIdentity, readAuth, rememberAuth, type CachedAuth } from '#lib/sync/session.ts';

/**
 * The session facts, from the two answers that carry them. Pure and exported because `/login`
 * fetches exactly this pair for its own landing decision and used to discard it — leaving
 * `authState` empty on the one path that reaches a shell without passing through here
 * (`shell/guard.ts` documents that gap).
 */
export function cachedAuthFrom(
	status: AuthStatus,
	person: Person,
	journals: Journal[]
): CachedAuth {
	const own = journals.find((journal) => journal.journaler_person_id === person.id);
	return {
		status,
		person_id: person.id,
		journal_id: own?.id ?? null,
		is_steward: person.is_steward,
		display_name: person.display_name,
		has_grants: journals.some((journal) => journal.journaler_person_id !== person.id),
		default_surface: person.default_surface ?? null
	};
}

/**
 * Who we are, remembered for the next boot and published for this one.
 *
 * A network failure falls back to the persisted answer, which is what lets an elder relaunch in
 * airplane mode and still land in their journal. Any other failure — a 401 above all —
 * propagates, because a server that *answered* outranks anything we cached.
 */
export async function identity(status: AuthStatus): Promise<CachedAuth | null> {
	try {
		const [person, journals] = await Promise.all([fetchMe(), listJournals()]);
		// The server has just named who this device belongs to. If that is somebody other than
		// the last person it belonged to, the mirror and its cursor are theirs and must go before
		// anything reads either. Ordered ahead of `putJournals` deliberately: the handover clears
		// the journal cache too, so refreshing it first would only wipe it.
		await adoptIdentity(db, person.id);
		const auth = cachedAuthFrom(status, person, journals);
		await rememberAuth(db, auth);
		// Journals carry no `rev` and never arrive through `pull`, so this is the only place they
		// refresh. The Viewer's feed and switcher render from the cache, which is what lets them
		// name a journal on an offline boot.
		await putJournals(db, journals);
		authState.set(auth);
		return auth;
	} catch (error) {
		if (error instanceof ApiError && error.status === 0) {
			const cached = await readAuth(db);
			authState.set(cached);
			return cached;
		}
		throw error;
	}
}

/** How long a set of session facts is treated as fresh enough to skip a refresh. */
const REFRESH_INTERVAL_MS = 60_000;

let lastRefreshedAt = 0;
let inFlight: Promise<CachedAuth | null> | null = null;

/**
 * Re-ask who we are, for an app that is already running.
 *
 * A promotion (`plans/complete/15 - multi-role-people/`), a new grant, or a retired journal
 * all change what a person can reach, and none of them arrive through `pull` — journals
 * carry no `rev`. Without this, an elder's PWA keeps whatever it booted with, and an elder's
 * PWA never signs out.
 *
 * Three properties, each load-bearing:
 *
 * * **Throttled.** `visibilitychange` fires on every app switch; a family flicking between apps
 *   must not produce a request each time.
 * * **Single-flight.** Two triggers must not both call `adoptIdentity`/`putJournals`, which
 *   write the mirror.
 * * **Silent on failure.** The shell is already on screen and usable. A background refresh that
 *   throws must leave the last known facts exactly as they are — blanking a working app because
 *   the network blinked is the worse answer, and it is the same reasoning `routeAfterClaim`
 *   states for not routing its failures through `bootStatus`. Revocation stays the boot gate's
 *   job, where the answer is awaited.
 *
 * Returns the facts in hand, refreshed or not. **Never navigates** — a refresh that discovers a
 * new journal must not pull a reading elder out of the entry they are in. The shells derive
 * their cross-links from `authState`, and `guardShell` re-runs at the next navigation.
 *
 * `now` is injectable so the throttle is testable without fake timers.
 */
export async function refreshIdentity(now: number = Date.now()): Promise<CachedAuth | null> {
	const known = authState.current;
	// Never booted: the boot path owns the first fetch, and `identity()` needs an `AuthStatus`
	// that only `fetchAuthStatus` can supply.
	if (known === null) return null;
	if (inFlight !== null) return inFlight;
	if (now - lastRefreshedAt < REFRESH_INTERVAL_MS) return known;

	lastRefreshedAt = now;
	inFlight = identity(known.status)
		.catch(() => known)
		.finally(() => {
			inFlight = null;
		});
	return inFlight;
}

/** Test seam only: forget the throttle so each case starts clean. */
export function resetIdentityRefresh(): void {
	lastRefreshedAt = 0;
	inFlight = null;
}
