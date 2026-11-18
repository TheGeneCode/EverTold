<script lang="ts">
	import { page } from '$app/state';
	import { resolve } from '$app/paths';
	import { entryHeading, entryPreview, memoryDateSummary } from '#lib/journaler/entryDisplay.ts';
	import { strings } from '#lib/strings.ts';
	import type { MirrorEntry, MirrorJournal } from '#lib/sync/db.ts';
	import { listEntries } from '#lib/sync/entries.ts';
	import { cachedJournal } from '#lib/sync/journals.ts';

	/**
	 * One journal, end to end — the same mirror list My Journal renders, read by the family
	 * rather than the writer. Nothing here decides visibility: every entry in the mirror is one
	 * the server already decided this person may read.
	 */

	let entries = $state<MirrorEntry[]>([]);
	let journal = $state<MirrorJournal | null>(null);
	let loading = $state(true);
	let failed = $state(false);

	$effect(() => {
		const id = page.params.id;
		if (!id) {
			failed = true;
			loading = false;
			return;
		}
		loading = true;
		failed = false;
		Promise.all([listEntries(id), cachedJournal(id)])
			.then(([found, cached]) => {
				entries = found;
				journal = cached ?? null;
			})
			.catch(() => (failed = true))
			.finally(() => (loading = false));
	});

	const writerName = $derived(journal?.journaler_display_name ?? '');
</script>

<svelte:head>
	<title>{journal ? strings.viewer.journalTitle(writerName) : strings.titles.viewerJournal}</title>
</svelte:head>

<h1 class="mt-4 text-2xl font-semibold" data-testid="viewer-journal-title">
	{journal ? strings.viewer.journalTitle(writerName) : strings.titles.viewerJournal}
</h1>

{#if loading}
	<p class="mt-4" data-testid="viewer-journal-loading">{strings.errors.loading}</p>
{:else if failed}
	<p class="mt-4" data-testid="viewer-journal-error">{strings.errors.offline}</p>
{:else if entries.length === 0}
	<div class="mt-8 text-center" data-testid="viewer-journal-empty">
		<p class="text-lg">{strings.viewer.journalEmpty(writerName)}</p>
	</div>
{:else}
	<ul class="mt-6 flex flex-col gap-5" data-testid="viewer-journal-list">
		{#each entries as entry (entry.id)}
			<li>
				<a
					class="flex min-h-touch-lg flex-col justify-center rounded-2xl border border-neutral-300 p-5"
					href={resolve('/(viewer)/read/[id]', { id: entry.id })}
					data-testid="viewer-journal-entry"
				>
					<h2 class="text-xl font-semibold">{entryHeading(entry)}</h2>
					<p class="mt-2 break-words text-neutral-700">{entryPreview(entry)}</p>
					<p class="mt-1 text-neutral-600">{memoryDateSummary(entry)}</p>
				</a>
			</li>
		{/each}
	</ul>
{/if}
