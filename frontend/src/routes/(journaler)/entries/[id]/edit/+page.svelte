<script lang="ts">
	import { page } from '$app/state';
	import EntryEditor from '#lib/components/EntryEditor.svelte';
	import type { MirrorEntry } from '#lib/sync/db.ts';
	import { getEntry } from '#lib/sync/entries.ts';
	import { strings } from '#lib/strings.ts';

	let entry = $state<MirrorEntry | null>(null);
	let failed = $state(false);

	$effect(() => {
		const id = page.params.id;
		if (!id) {
			failed = true;
			return;
		}
		// A miss is "not in this device's mirror" — gone, never visible, or not pulled yet. It
		// renders as kind copy, never a crash: the elder did nothing wrong by following an old
		// link.
		getEntry(id)
			.then((found) => {
				if (found === undefined) failed = true;
				else entry = found;
			})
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
	<p class="mt-4" data-testid="edit-loading" data-busy>{strings.errors.loading}</p>
{/if}
