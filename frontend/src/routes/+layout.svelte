<script lang="ts">
	import './layout.css';
	import favicon from '$lib/assets/favicon.svg';
	import { goto } from '$app/navigation';
	import { resolve } from '$app/paths';
	import { page } from '$app/state';
	import { fetchAuthStatus } from '$lib/api/auth';
	import { decideBootRoute } from '$lib/session';
	import { strings } from '$lib/strings';

	let { children } = $props();
	let ready = $state(false);
	let failed = $state(false);
	// The check runs exactly once per load: a redirect changes `page.url`, and without this
	// guard the effect would re-enter and ask the server again on every navigation.
	let checked = false;

	$effect(() => {
		if (checked) return;
		checked = true;
		fetchAuthStatus()
			.then((status) => {
				const route = decideBootRoute(status, page.url.pathname);
				if (route.kind === 'redirect') return goto(resolve(route.to), { replaceState: true });
			})
			.then(() => (ready = true))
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
