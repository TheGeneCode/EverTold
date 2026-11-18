<script lang="ts">
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { resolve } from '$app/paths';
	import HighlightedBody from '#lib/components/HighlightedBody.svelte';
	import ReactionSentences from '#lib/components/ReactionSentences.svelte';
	import { downloadArchive, entryExportUrl } from '#lib/api/export.ts';
	import { entryBadge, entryHeading, memoryDateSummary } from '#lib/journaler/entryDisplay.ts';
	import type { MirrorEntry } from '#lib/sync/db.ts';
	import { getEntry, trashEntry } from '#lib/sync/entries.ts';
	import { strings } from '#lib/strings.ts';

	let entry = $state<MirrorEntry | null>(null);
	let failed = $state(false);
	let error = $state<string | null>(null);

	$effect(() => {
		const id = page.params.id;
		if (!id) {
			failed = true;
			return;
		}
		// A miss is "not in this device's mirror", which covers gone, never-visible, and
		// not-pulled-yet alike. Kind copy, never a crash: the elder did nothing wrong by
		// following an old link.
		getEntry(id)
			.then((found) => {
				if (found === undefined) failed = true;
				else entry = found;
			})
			.catch(() => (failed = true));
	});

	const badge = $derived(entry === null ? null : entryBadge(entry));

	const occurred = $derived(entry === null ? null : memoryDateSummary(entry));

	/** The words that led here, when a search did. Highlighted in the body, never shown as text. */
	const q = $derived(page.url.searchParams.get('q') ?? '');

	async function trash(): Promise<void> {
		if (entry === null) return;
		try {
			await trashEntry(entry.id);
			// No confirmation dialog (§12): the trash *is* the undo, and it holds for 30 days.
			await goto(resolve('/(journaler)/journal'));
		} catch {
			error = strings.errors.generic;
		}
	}

	let exportError = $state('');

	async function saveAsFile(): Promise<void> {
		if (entry === null) return;
		exportError = '';
		try {
			await downloadArchive(entryExportUrl(entry.id), 'memory.zip');
		} catch {
			exportError = strings.errors.generic;
		}
	}
</script>

<svelte:head><title>{strings.titles.entry}</title></svelte:head>

{#if entry}
	<article class="mt-4" data-print="entry" data-testid="entry-read">
		{#if entry.answered_prompt_text}
			<p class="text-neutral-600" data-print="question">
				{strings.prompts.answeringHeading}
				<span class="italic">{entry.answered_prompt_text}</span>
			</p>
		{/if}

		<div class="flex flex-wrap items-baseline gap-3">
			<h1 class="text-2xl font-semibold">{entryHeading(entry)}</h1>
			{#if badge}
				<span
					class="no-print rounded-full bg-neutral-200 px-3 py-1 text-base text-neutral-800"
					data-testid={badge.testId}
				>
					{badge.label}
				</span>
			{/if}
		</div>

		{#if occurred}
			<p class="mt-1 text-neutral-600" data-print="date">{occurred}</p>
		{/if}

		<div data-print="body">
			<HighlightedBody text={entry.body} query={q} testId="entry-body-read" />
		</div>

		<ReactionSentences entryId={entry.id} />

		<a
			class="no-print mt-8 flex min-h-touch-lg w-full items-center justify-center rounded-2xl bg-neutral-900 px-6 text-xl font-semibold text-white"
			href={resolve('/(journaler)/entries/[id]/edit', { id: entry.id })}
			data-testid="entry-edit-link"
		>
			{strings.journal.edit}
		</a>

		<!-- The print keepsake actions: printing the page as-is, or saving this one memory as
			 its own file. Both no-print — neither belongs on the paper it produces. -->
		<div class="no-print mt-6 flex flex-col gap-3">
			<button
				type="button"
				class="min-h-touch w-full rounded-xl border border-neutral-400"
				onclick={() => window.print()}
				data-testid="entry-print"
			>
				{strings.exportArchive.entryPrint}
			</button>
			<button
				type="button"
				class="min-h-touch w-full rounded-xl border border-neutral-400"
				onclick={saveAsFile}
				data-testid="entry-export"
			>
				{strings.exportArchive.entrySave}
			</button>
			{#if exportError}
				<p class="text-neutral-700" role="status">{exportError}</p>
			{/if}
		</div>

		<!-- Deliberately far from the primary action and visually separated (§12): moving a
			 memory to the trash must never be a mis-tap away from editing it. -->
		<div class="no-print mt-16 border-t border-neutral-300 pt-6">
			<button
				type="button"
				class="min-h-touch w-full rounded-xl border border-neutral-400 text-neutral-700"
				onclick={trash}
				data-testid="entry-trash"
			>
				{strings.journal.remove}
			</button>
			{#if error}
				<p class="mt-2 text-neutral-700" role="status">{error}</p>
			{/if}
		</div>
	</article>
{:else if failed}
	<p class="mt-4" data-testid="entry-read-error">{strings.errors.generic}</p>
{:else}
	<p class="mt-4" data-testid="entry-read-loading">{strings.errors.loading}</p>
{/if}
