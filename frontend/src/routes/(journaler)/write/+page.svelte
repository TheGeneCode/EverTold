<script lang="ts">
	import { fetchMe } from '$lib/api/auth';
	import { listJournals, type Journal } from '$lib/api/journals';
	import EntryEditor from '$lib/components/EntryEditor.svelte';
	import { strings } from '$lib/strings';

	let journal = $state<Journal | null>(null);
	let failed = $state(false);

	$effect(() => {
		Promise.all([fetchMe(), listJournals()])
			.then(([me, journals]) => {
				// A person can appear in several journals as a viewer; the one they *write* in is the
				// one they are the Journaler of.
				const own = journals.find((candidate) => candidate.journaler_person_id === me.id);
				if (own) journal = own;
				else failed = true;
			})
			.catch(() => (failed = true));
	});
</script>

<svelte:head><title>{strings.titles.write}</title></svelte:head>

{#if journal}
	<h1 class="mt-4 text-2xl font-semibold">{strings.journaler.tabWrite}</h1>
	<EntryEditor entry={null} journalId={journal.id} />
{:else if failed}
	<p class="mt-4" data-testid="write-error">{strings.errors.offline}</p>
{:else}
	<p class="mt-4" data-testid="write-loading">{strings.errors.loading}</p>
{/if}
