<script lang="ts">
	import { resolve } from '$app/paths';
	import { fetchMe, type Person } from '$lib/api/auth';
	import TodaysQuestion from '$lib/components/TodaysQuestion.svelte';
	import { ownJournalId } from '$lib/journaler/ownJournal';
	import { strings } from '$lib/strings';

	let person = $state<Person | null>(null);
	let journalId = $state<string | null>(null);
	let failed = $state(false);
	let settled = $state(false);

	$effect(() => {
		// The greeting is the one thing here that needs the network, and it is also the one
		// thing that can be done without: a nameless hello beats an error screen. Deliberately
		// does NOT set `failed` — see the journal gate below.
		fetchMe()
			.then((me) => (person = me))
			.catch(() => {});
	});

	$effect(() => {
		// Cache first, same reasoning as the Write page: the question card is the other screen
		// an elder reaches for with no connection. This is what the screen actually gates on —
		// with a journal id, Home works offline; without one there is nothing to show.
		ownJournalId()
			.then((id) => {
				if (id === null) failed = true;
				else journalId = id;
			})
			.catch(() => (failed = true))
			.finally(() => (settled = true));
	});
</script>

<svelte:head><title>{strings.titles.home}</title></svelte:head>

{#if journalId}
	{#if person}
		<h1 class="mt-4 text-2xl font-semibold">{strings.home.greeting(person.display_name)}</h1>
	{/if}

	<section class="mt-6 rounded-xl border border-neutral-300 p-4" data-testid="question-slot">
		<h2 class="text-lg font-semibold">{strings.home.questionHeading}</h2>
		<div class="mt-2">
			<TodaysQuestion {journalId} />
		</div>
	</section>

	<!-- Secondary, deliberately (UX-PRINCIPLES §7): today's question above is the one primary
		 action on this screen. Same testid and destination as before — only the styling changed,
		 so a Journaler who wants to start a blank entry still can. -->
	<a
		href={resolve('/write')}
		class="mt-6 flex min-h-touch items-center justify-center underline"
		data-testid="home-write"
	>
		{strings.home.write}
	</a>
{:else if settled && failed}
	<p class="mt-4" data-testid="home-error">{strings.errors.offline}</p>
{:else}
	<p class="mt-4" data-testid="home-loading">{strings.errors.loading}</p>
{/if}
