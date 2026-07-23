<script lang="ts">
	import EntryEditor from '$lib/components/EntryEditor.svelte';
	import { ownJournalId } from '$lib/journaler/ownJournal';
	import { strings } from '$lib/strings';

	let journalId = $state<string | null>(null);
	let failed = $state(false);

	$effect(() => {
		// Cache first, so Write opens with no connection — the one screen an elder is most
		// likely to reach for in airplane mode.
		ownJournalId()
			.then((id) => {
				if (id === null) failed = true;
				else journalId = id;
			})
			.catch(() => (failed = true));
	});
</script>

<svelte:head><title>{strings.titles.write}</title></svelte:head>

{#if journalId}
	<h1 class="mt-4 text-2xl font-semibold">{strings.journaler.tabWrite}</h1>
	<EntryEditor entry={null} {journalId} />
{:else if failed}
	<p class="mt-4" data-testid="write-error">{strings.errors.offline}</p>
{:else}
	<p class="mt-4" data-testid="write-loading">{strings.errors.loading}</p>
{/if}
