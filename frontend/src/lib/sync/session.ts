import type { AuthStatus } from '#lib/api/auth.ts';
import type { EvertoldDb } from '#lib/sync/db.ts';
import { wipeMirror } from '#lib/sync/mirror.ts';

const AUTH_KEY = 'auth';

export interface CachedAuth {
	status: AuthStatus;
	person_id: string;
	journal_id: string | null;
	is_steward: boolean;
	/**
	 * What the family calls them. Cached because the guided facts form writes the `self` life
	 * fact under this name, and that screen has to work with no connection — `/auth/me` cannot
	 * be asked for it there. `null` on a session remembered before this field existed.
	 */
	display_name: string | null;
	/**
	 * Whether this person can read a journal somebody else writes. Cached alongside
	 * `journal_id` because the offline boot path decides the landing route from these two
	 * alone, and a returning Viewer must reach their feed with no connection.
	 */
	has_grants: boolean;
	/**
	 * Which app this person's family chose for them. Cached alongside the two flags above
	 * because the offline boot path decides the landing route from these three alone, and a
	 * Steward who writes must relaunch into their journal with no connection, not into admin.
	 * `null` on a session remembered before this field existed.
	 */
	default_surface: 'admin' | 'journal' | 'feed' | null;
}

/**
 * Remember who the server last said we were, so the shell can boot with no network.
 *
 * `+layout.svelte` blocks all rendering on `fetchAuthStatus()`, which means without this the
 * app cannot start offline at all — the whole point of the phase.
 *
 * This is a cache of a server answer, never an authority. A *real* 401 (the request reached
 * the server and it said no) calls `forgetAuth` and wipes the mirror, so a Steward revoking a
 * device takes effect the instant that device has a connection. Only a network failure —
 * `ApiError.status === 0` — is allowed to fall back to this.
 */
export async function rememberAuth(db: EvertoldDb, auth: CachedAuth): Promise<void> {
	await db.meta.put({ key: AUTH_KEY, value: auth });
}

export async function readAuth(db: EvertoldDb): Promise<CachedAuth | null> {
	const row = await db.meta.get(AUTH_KEY);
	const cached = row?.value as CachedAuth | undefined;
	if (cached === undefined) return null;
	// A session remembered before these fields existed is still a valid session. Defaulting
	// them keeps a returning device booting; the first online boot rewrites the row with the
	// truth. `default_surface: null` is also its real "no choice made" value, so an old row
	// and a new unset one behave identically.
	return {
		...cached,
		has_grants: cached.has_grants ?? false,
		default_surface: cached.default_surface ?? null
	};
}

export async function forgetAuth(db: EvertoldDb): Promise<void> {
	await db.meta.delete(AUTH_KEY);
}

/**
 * Hand this device over to a different person, throwing away everything the last one left.
 *
 * IndexedDB is scoped to the browser profile, but every row in it is scoped to whoever was
 * signed in when it was written — and nothing reconciled the two, so a second person signing in
 * on the same device inherited all of it, in the two worst ways at once:
 *
 * * **The pull cursor.** `pull` sends rows with `rev > cursor`, so the previous person's high
 *   water mark silently withholds every row at or below it that the new person is allowed to
 *   read. A cursor only ever moves forward, so those rows are never sent later either — the
 *   memory is simply missing from the device, for good, while search (server-side) still finds
 *   it and the mirror-only reading view says it is not here.
 * * **The rows themselves.** Every read path is mirror-first, and an incremental pull only
 *   tombstones what it revisits — so a Journaler's private drafts stay legible to whoever signs
 *   in next on the family iPad.
 *
 * `meta` is cleared whole rather than key by key. Every key in it (the cursor, the remembered
 * session, the read watermark, the conflict decisions) describes one person's relationship with
 * this device, and trying to enumerate them is exactly what went wrong the first time.
 *
 * The outbox is deliberately left alone: it holds writes the server has never seen, which is
 * the one thing this app may not discard. Those ops still belong to the person who queued
 * them — `enqueue()` stamps `person_id` on every row, and `claim()` only ever offers the
 * current person's ops to the network, so the previous person's writes wait here, intact,
 * for them to sign back in rather than being pushed under this new session and rejected.
 *
 * Returns whether the device actually changed hands.
 */
export async function adoptIdentity(db: EvertoldDb, personId: string): Promise<boolean> {
	const cached = await readAuth(db);
	// No remembered session means nothing stale to inherit; the same person is every ordinary
	// boot, and wiping there would re-pull the whole journal on every launch.
	if (cached === null || cached.person_id === personId) return false;
	await db.transaction(
		'rw',
		[db.entries, db.prompts, db.facts, db.reactions, db.journals, db.meta],
		async () => {
			await wipeMirror(db);
			await db.meta.clear();
		}
	);
	return true;
}
