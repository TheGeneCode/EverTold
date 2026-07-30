import type { AuthStatus } from '$lib/api/auth';
import type { EvertoldDb } from '$lib/sync/db';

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
	return (row?.value as CachedAuth | undefined) ?? null;
}

export async function forgetAuth(db: EvertoldDb): Promise<void> {
	await db.meta.delete(AUTH_KEY);
}
