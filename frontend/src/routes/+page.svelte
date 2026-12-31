<script lang="ts">
	import { fetchHealth, describeHealth, type HealthView } from '#lib/health.ts';
	import { strings } from '#lib/strings.ts';

	let view = $state<HealthView | null>(null);
	let failed = $state(false);

	$effect(() => {
		fetchHealth()
			.then((report) => (view = describeHealth(report)))
			.catch(() => (failed = true));
	});
</script>

<svelte:head><title>{strings.titles.app}</title></svelte:head>

<main class="mx-auto flex min-h-screen max-w-xl flex-col items-center justify-center gap-6 p-6">
	<h1 class="text-2xl font-semibold">{strings.appName}</h1>
	{#if failed}
		<p data-testid="health-error">{strings.health.error}</p>
	{:else if view === null}
		<p data-testid="health-loading" data-busy>{strings.health.loading}</p>
	{:else}
		<p data-testid="health-headline">{view.headline}</p>
		<p data-testid="health-detail">{view.detail}</p>
		<button class="min-h-touch-lg w-full rounded-xl bg-neutral-800 text-lg text-white">
			{strings.health.placeholderAction}
		</button>
	{/if}
</main>
