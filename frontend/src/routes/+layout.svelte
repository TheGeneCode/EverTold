<script lang="ts">
	import './layout.css';
	import favicon from '#lib/assets/favicon.svg';
	import { goto } from '$app/navigation';
	import { resolve } from '$app/paths';
	import { page } from '$app/state';
	import { fetchAuthStatus, type AuthStatus } from '#lib/api/auth.ts';
	import { ApiError } from '#lib/api/client.ts';
	import { identity, refreshIdentity } from '#lib/boot/identity.ts';
	import { takeClaimIntent } from '#lib/boot/claimIntent.ts';
	import { refreshFeatures } from '#lib/features/store.svelte.ts';
	import { requestPersistence } from '#lib/pwa/storage.ts';
	import { watchForUpdates } from '#lib/pwa/update.ts';
	import { decideBootRoute, LANDING_ROUTE_ID, landingRouteFor } from '#lib/session.ts';
	import { db } from '#lib/sync/db.ts';
	import { engine } from '#lib/sync/engine.ts';
	import { wipeMirror } from '#lib/sync/mirror.ts';
	import { forgetAuth, readAuth } from '#lib/sync/session.ts';
	import { strings } from '#lib/strings.ts';

	let { children } = $props();
	let ready = $state(false);
	let failed = $state(false);
	/** Boot is taking long enough to need explaining. A quick start never shows the line. */
	let slow = $state(false);
	const SLOW_BOOT_MS = 400;
	// The check runs exactly once per load: a redirect changes `page.url`, and without this
	// guard the effect would re-enter and ask the server again on every navigation.
	let checked = false;
	/** Serialises the landing decision so two triggers cannot both navigate. */
	let landing = false;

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
			// Taken before the await, not after: `routeFromRoot` is reachable from two effects (boot
			// and the post-claim re-entry) and the `landing` latch only serialises them, it does not
			// order them. Reading the one-shot store first means whichever call wins the latch is the
			// one that spends the intent, and the other finds it already gone.
			const intent = takeClaimIntent();
			const auth = await identity(status);
			if (auth === null) return;
			const to = landingRouteFor(
				{
					is_steward: auth.is_steward,
					has_own_journal: auth.journal_id !== null,
					has_grants: auth.has_grants,
					default_surface: auth.default_surface
				},
				intent
			);
			// A person with neither a journal nor a grant legitimately lands on '/': there is no
			// app to send them to, and an empty feed would look broken rather than explain itself.
			if (to !== '/') await goto(resolve(LANDING_ROUTE_ID[to]), { replaceState: true });
		} finally {
			landing = false;
		}
	}

	$effect(() => {
		if (ready || failed) return;
		const timer = setTimeout(() => (slow = true), SLOW_BOOT_MS);
		return () => clearTimeout(timer);
	});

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

	/**
	 * Foreground refresh. Journals never arrive through `pull`, so this is the only way an app
	 * that is already open learns it has been given one
	 * (`plans/complete/15 - multi-role-people/`) — or has lost a grant. Deliberately does not
	 * navigate: the shells read `authState` and update in place.
	 */
	$effect(() => {
		if (!ready) return;
		const onVisible = () => {
			if (document.visibilityState !== 'visible') return;
			void refreshIdentity();
		};
		document.addEventListener('visibilitychange', onVisible);
		return () => document.removeEventListener('visibilitychange', onVisible);
	});

	// Started after boot, not at module load: a signed-out visitor has nothing to sync, and
	// starting earlier would fire a push before we know who we are.
	$effect(() => {
		if (!ready) return;
		// Best-effort and never surfaced: it protects the outbox from eviction (pwa/storage.ts).
		void requestPersistence();
		const stopEngine = engine.start();
		const stopUpdates = watchForUpdates();
		// Feature switches: once now, then after each sync cycle settles. A failed fetch keeps
		// the cached value (features/cache.ts), so offline never flips the recorder.
		void refreshFeatures();
		let previous = engine.state();
		const stopFeatures = engine.subscribe((next) => {
			if (previous === 'syncing' && next === 'idle') void refreshFeatures();
			previous = next;
		});
		return () => {
			stopEngine();
			stopUpdates();
			stopFeatures();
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
{:else if slow}
	<main class="mx-auto flex min-h-screen max-w-xl flex-col items-center justify-center gap-6 p-6">
		<p role="status" data-testid="boot-loading" data-busy>{strings.errors.loading}</p>
	</main>
{/if}
