<script lang="ts">
	import './layout.css';
	import favicon from '$lib/assets/favicon.svg';
	import { goto } from '$app/navigation';
	import { resolve } from '$app/paths';
	import { page } from '$app/state';
	import { fetchAuthStatus, fetchMe, type AuthStatus } from '$lib/api/auth';
	import { listJournals } from '$lib/api/journals';
	import { decideBootRoute, decideLandingRoute } from '$lib/session';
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
	 * `/` is a page for no one: send a signed-in person to the app they belong in — Steward
	 * admin, or the Journaler home.
	 */
	async function routeFromRoot(status: AuthStatus): Promise<void> {
		// Signed out on '/' is the boot gate's business, and it has already answered it.
		if (!status.signed_in || landing) return;
		landing = true;
		try {
			const [person, journals] = await Promise.all([fetchMe(), listJournals()]);
			const to = decideLandingRoute(person, journals);
			// A Viewer legitimately lands on '/' until their screens arrive in phase 8.
			if (to !== '/') await goto(resolve(to), { replaceState: true });
		} finally {
			landing = false;
		}
	}

	$effect(() => {
		if (checked) return;
		checked = true;
		fetchAuthStatus()
			.then(async (status) => {
				const route = decideBootRoute(status, page.url.pathname);
				if (route.kind === 'redirect') {
					await goto(resolve(route.to), { replaceState: true });
					return;
				}
				if (page.url.pathname === '/') await routeFromRoot(status);
			})
			.then(() => (ready = true))
			.catch(() => (failed = true));
	});

	/**
	 * Arriving at '/' *after* boot. Claiming a link ends with `goto('/')` from `/join`, which
	 * the boot gate deliberately leaves alone — and at the moment that gate ran the claimer was
	 * still signed out, so its answer is stale by the time they have a session. Without this a
	 * newly claimed Journaler was stranded on the root placeholder instead of reaching home,
	 * which is the first screen they ever see.
	 */
	$effect(() => {
		if (!ready || page.url.pathname !== '/') return;
		fetchAuthStatus()
			.then(routeFromRoot)
			.catch(() => (failed = true));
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
