<script lang="ts">
	import { page } from '$app/state';
	import { getEntry, type Entry } from '$lib/api/entries';
	import EntryEditor from '$lib/components/EntryEditor.svelte';
	import { strings } from '$lib/strings';

	let entry = $state<Entry | null>(null);
	let failed = $state(false);

	$effect(() => {
		const id = page.params.id;
		if (!id) {
			failed = true;
			return;
		}
		getEntry(id)
			.then((found) => (entry = found))
			// An entry that is gone (or was never visible) is a 404 from the API. It renders as kind
			// copy, never a crash — the elder did nothing wrong by following an old link.
			.catch(() => (failed = true));
	});
</script>

<svelte:head><title>{strings.titles.entryEdit}</title></svelte:head>

{#if entry}
	<h1 class="mt-4 text-2xl font-semibold">{entry.title ?? strings.editor.titlePlaceholder}</h1>
	<EntryEditor {entry} journalId={entry.journal_id} />
{:else if failed}
	<p class="mt-4" data-testid="edit-error">{strings.errors.generic}</p>
{:else}
	<p class="mt-4" data-testid="edit-loading">{strings.errors.loading}</p>
{/if}
