<script lang="ts">
	import './layout.css';
	import favicon from '$lib/assets/favicon.svg';
	import { goto } from '$app/navigation';
	import { resolve } from '$app/paths';
	import { page } from '$app/state';
	import { fetchAuthStatus, fetchMe, type AuthStatus } from '$lib/api/auth';
	import { ApiError } from '$lib/api/client';
	import { listJournals } from '$lib/api/journals';
	import { requestPersistence } from '$lib/pwa/storage';
	import { watchForUpdates } from '$lib/pwa/update';
	import { decideBootRoute, landingRouteFor } from '$lib/session';
	import { db } from '$lib/sync/db';
	import { engine } from '$lib/sync/engine';
	import { putJournals, wipeMirror } from '$lib/sync/mirror';
	import {
		adoptIdentity,
		forgetAuth,
		readAuth,
		rememberAuth,
		type CachedAuth
	} from '$lib/sync/session';
	import { strings } from '$lib/strings';

	let { children } = $props();
	let ready = $state(false);
	let failed = $state(false);
	// The check runs exactly once per load: a redirect changes `page.url`, and without this
	// guard the effect would re-enter and ask the server again on every navigation.
	let checked = false;
	/** Serialises the landing decision so two triggers cannot both navigate. */
	let landing = false;

	/**
	 * Who we are, remembered for the next boot.
	 *
	 * A network failure falls back to the persisted answer, which is what lets an elder
	 * relaunch in airplane mode and still land in their journal. Any other failure — a 401
	 * above all — propagates, because a server that *answered* outranks anything we cached.
	 */
	async function identity(status: AuthStatus): Promise<CachedAuth | null> {
		try {
			const [person, journals] = await Promise.all([fetchMe(), listJournals()]);
			// The server has just named who this device belongs to. If that is somebody other than
			// the last person it belonged to, the mirror and its cursor are theirs and must go
			// before anything reads either. Ordered ahead of `putJournals` deliberately: the
			// handover clears the journal cache too, so refreshing it first would only wipe it.
			await adoptIdentity(db, person.id);
			const own = journals.find((journal) => journal.journaler_person_id === person.id);
			const auth: CachedAuth = {
				status,
				person_id: person.id,
				journal_id: own?.id ?? null,
				is_steward: person.is_steward,
				display_name: person.display_name,
				has_grants: journals.some((journal) => journal.journaler_person_id !== person.id),
				default_surface: person.default_surface ?? null
			};
			await rememberAuth(db, auth);
			// Journals carry no `rev` and never arrive through `pull`, so this is the only place
			// they refresh. The Viewer's feed and switcher render from the cache, which is what
			// lets them name a journal on an offline boot.
			await putJournals(db, journals);
			return auth;
		} catch (error) {
			if (error instanceof ApiError && error.status === 0) return readAuth(db);
			throw error;
		}
	}

	/**
	 * Boot without a network.
	 *
	 * Only `ApiError.status === 0` — the request never reached anyone — may fall back to the
	 * remembered session. A 401 means the server *answered* and said no, so the cached auth
	 * and the mirror are both dropped: a Steward revoking a device takes effect the moment
	 * that device has a connection. `null` means "we genuinely do not know", which is the
	 * only case that still renders the boot error.
	 */
	async function bootStatus(): Promise<AuthStatus | null> {
		try {
			const status = await fetchAuthStatus();
			if (status.signed_in) {
				await identity(status);
			} else {
				await forgetAuth(db);
				await wipeMirror(db);
			}
			return status;
		} catch (error) {
			if (error instanceof ApiError && error.status === 0) {
				return (await readAuth(db))?.status ?? null;
			}
			if (error instanceof ApiError && error.status === 401) {
				await forgetAuth(db);
				await wipeMirror(db);
			}
			return null;
		}
	}

	/**
	 * `/` is a page for no one: send a signed-in person to the app they belong in — Steward
	 * admin, the Journaler home, or the Viewer's feed.
	 */
	async function routeFromRoot(status: AuthStatus): Promise<void> {
		// Signed out on '/' is the boot gate's business, and it has already answered it.
		if (!status.signed_in || landing) return;
		landing = true;
		try {
			const auth = await identity(status);
			if (auth === null) return;
			const to = landingRouteFor({
				is_steward: auth.is_steward,
				has_own_journal: auth.journal_id !== null,
				has_grants: auth.has_grants,
				default_surface: auth.default_surface
			});
			// A person with neither a journal nor a grant legitimately lands on '/': there is no
			// app to send them to, and an empty feed would look broken rather than explain itself.
			if (to !== '/') await goto(resolve(to), { replaceState: true });
		} finally {
			landing = false;
		}
	}

	$effect(() => {
		if (checked) return;
		checked = true;
		bootStatus()
			.then(async (status) => {
				if (status === null) {
					failed = true;
					return;
				}
				const route = decideBootRoute(status, page.url.pathname);
				if (route.kind === 'redirect') {
					await goto(resolve(route.to), { replaceState: true });
				} else if (page.url.pathname === '/') {
					await routeFromRoot(status);
				}
				ready = true;
			})
			.catch(() => (failed = true));
	});

	/**
	 * Arriving at '/' *after* boot. Claiming a link ends with `goto('/')` from `/join`, which
	 * the boot gate deliberately leaves alone — and at the moment that gate ran the claimer was
	 * still signed out, so its answer is stale by the time they have a session. Without this a
	 * newly claimed Journaler was stranded on the root placeholder instead of reaching home,
	 * which is the first screen they ever see.
	 *
	 * Unlike the boot gate this never sets `failed`: the shell is already on screen, and
	 * blanking a working app because the network blinked is the worse answer.
	 *
	 * It deliberately asks `fetchAuthStatus` directly rather than reusing `bootStatus`, because
	 * `bootStatus` wipes the mirror on a signed-out answer and this call is fire-and-forget. The
	 * claim has only just set the session cookie, so this request can still be answered
	 * `signed_in: false`; routed through `bootStatus` that stale answer would land *after* the
	 * writer had moved on and erase a mirror holding their entry — My Journal would go empty
	 * under them. Revocation stays the boot gate's job, where the answer is awaited.
	 */
	async function routeAfterClaim(): Promise<void> {
		try {
			const status = await fetchAuthStatus();
			if (status.signed_in) await routeFromRoot(status);
		} catch {
			// The shell is up and usable; a failed re-check leaves it exactly as it is.
		}
	}

	$effect(() => {
		if (!ready || page.url.pathname !== '/') return;
		void routeAfterClaim();
	});

	// Started after boot, not at module load: a signed-out visitor has nothing to sync, and
	// starting earlier would fire a push before we know who we are.
	$effect(() => {
		if (!ready) return;
		// Best-effort and never surfaced: it protects the outbox from eviction (pwa/storage.ts).
		void requestPersistence();
		const stopEngine = engine.start();
		const stopUpdates = watchForUpdates();
		return () => {
			stopEngine();
			stopUpdates();
		};
	});
</script>

<svelte:head><link rel="icon" href={favicon} /></svelte:head>

{#if failed}
	<main class="mx-auto flex min-h-screen max-w-xl flex-col items-center justify-center gap-6 p-6">
		<p data-testid="boot-error">{strings.errors.offline}</p>
	</main>
{:else if ready}
	{@render children()}
{/if}
