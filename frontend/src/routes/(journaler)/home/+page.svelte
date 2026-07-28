<script lang="ts">
	import { resolve } from '$app/paths';
	import { fetchMe, type Person } from '$lib/api/auth';
	import TodaysQuestion from '$lib/components/TodaysQuestion.svelte';
	import { ownJournalId } from '$lib/journaler/ownJournal';
	import { strings } from '$lib/strings';

	let person = $state<Person | null>(null);
	let failed = $state(false);
	let journalId = $state<string | null>(null);

	$effect(() => {
		fetchMe()
			.then((me) => (person = me))
			.catch(() => (failed = true));
	});

	$effect(() => {
		// Cache first, same reasoning as the Write page: the question card is the other screen
		// an elder reaches for with no connection.
		ownJournalId()
			.then((id) => (journalId = id))
			.catch(() => {});
	});
</script>

<svelte:head><title>{strings.titles.home}</title></svelte:head>

{#if person}
	<h1 class="mt-4 text-2xl font-semibold">{strings.home.greeting(person.display_name)}</h1>

	<section class="mt-6 rounded-xl border border-neutral-300 p-4" data-testid="question-slot">
		<h2 class="text-lg font-semibold">{strings.home.questionHeading}</h2>
		{#if journalId}
			<div class="mt-2">
				<TodaysQuestion {journalId} />
			</div>
		{/if}
	</section>

	<!-- One primary action (UX-PRINCIPLES §7): nothing else on the screen competes with it. -->
	<a
		href={resolve('/write')}
		class="mt-6 flex min-h-touch-lg w-full items-center justify-center rounded-xl bg-neutral-800 text-lg text-white"
		data-testid="home-write"
	>
		{strings.home.write}
	</a>
{:else if failed}
	<p class="mt-4" data-testid="home-error">{strings.errors.offline}</p>
{:else}
	<p class="mt-4" data-testid="home-loading">{strings.errors.loading}</p>
{/if}
