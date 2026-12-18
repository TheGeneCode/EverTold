<script lang="ts">
	import { onMount } from 'svelte';
	import { goto } from '$app/navigation';
	import { resolve } from '$app/paths';
	import { describeAbout, fetchAbout, type AboutView } from '#lib/about.ts';
	import { strings } from '#lib/strings.ts';

	// AGPL-3.0 §13 source offer. Renders instantly from the offline-safe fallback, then upgrades
	// to the server's version and (possibly fork-specific) source URL when it answers.
	let view = $state<AboutView>(describeAbout(null));

	onMount(() => {
		fetchAbout()
			.then((report) => (view = describeAbout(report)))
			.catch(() => {
				// Offline: the fallback already on screen still names the licence and the source.
			});
	});

	function goBack(): void {
		if (history.length > 1) {
			history.back();
		} else {
			void goto(resolve('/'));
		}
	}
</script>

<svelte:head><title>{strings.titles.aboutEvertold}</title></svelte:head>

<main
	class="mx-auto flex min-h-screen max-w-xl flex-col justify-center gap-6 p-6"
	data-testid="about-evertold"
>
	<h1 class="text-2xl font-semibold">{strings.about.heading}</h1>
	<p class="text-lg text-neutral-700">{strings.about.intro}</p>
	<p class="text-lg text-neutral-700" data-testid="about-version">{view.versionLine}</p>
	<p class="text-lg text-neutral-700">{strings.about.licence}</p>
	<!-- eslint-disable svelte/no-navigation-without-resolve -- external source URL, not a SvelteKit route -->
	<a
		class="flex min-h-touch items-center underline"
		href={view.sourceUrl}
		rel="noopener noreferrer"
		data-testid="about-source-link"
	>
		{strings.about.sourceLink}
	</a>
	<!-- eslint-enable svelte/no-navigation-without-resolve -->
	<button
		type="button"
		class="min-h-touch rounded border border-neutral-400 px-4"
		data-testid="about-back"
		onclick={goBack}
	>
		{strings.about.back}
	</button>
</main>
