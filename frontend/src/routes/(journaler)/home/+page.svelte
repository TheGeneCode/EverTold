<script lang="ts">
	import { fetchMe, type Person } from '$lib/api/auth';
	import { strings } from '$lib/strings';

	let person = $state<Person | null>(null);
	let failed = $state(false);

	$effect(() => {
		fetchMe()
			.then((me) => (person = me))
			.catch(() => (failed = true));
	});
</script>

{#if person}
	<h1 class="mt-4 text-2xl font-semibold">{strings.home.greeting(person.display_name)}</h1>

	<!-- The prompt slot. Phase 6 replaces the paragraph with the real question; the section,
		 its heading, and its testid stay put so that phase fills a container that already exists. -->
	<section class="mt-6 rounded-xl border border-neutral-300 p-4" data-testid="question-slot">
		<h2 class="text-lg font-semibold">{strings.home.questionHeading}</h2>
		<p class="mt-2 text-neutral-600">{strings.home.questionPlaceholder}</p>
	</section>

	<!-- One primary action (UX-PRINCIPLES §7): nothing else on the screen competes with it.
		 Phase 3 creates /write; the route does not resolve yet, so resolve() cannot be used. -->
	<!-- eslint-disable svelte/no-navigation-without-resolve -->
	<a
		href="/write"
		class="mt-6 flex min-h-touch-lg w-full items-center justify-center rounded-xl bg-neutral-800 text-lg text-white"
		data-testid="home-write"
	>
		{strings.home.write}
	</a>
	<!-- eslint-enable svelte/no-navigation-without-resolve -->
{:else if failed}
	<p class="mt-4" data-testid="home-error">{strings.errors.offline}</p>
{:else}
	<p class="mt-4" data-testid="home-loading">{strings.errors.loading}</p>
{/if}
