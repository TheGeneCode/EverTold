<script lang="ts">
	import { page } from '$app/state';
	import { resolve } from '$app/paths';
	import { entryHeading, memoryDateSummary } from '$lib/journaler/entryDisplay';
	import { strings } from '$lib/strings';
	import type { MirrorEntry } from '$lib/sync/db';
	import { getEntry } from '$lib/sync/entries';
	import { cachedJournal } from '$lib/sync/journals';

	/**
	 * The Viewer's reading view.
	 *
	 * It lives at `/read/[id]` rather than `/entries/[id]`: route groups do not change the URL,
	 * so a second `entries/[id]` page would collide with the Journaler's at the same path. The
	 * separate path is also the honest one — this screen owns nothing, and the Journaler's does.
	 *
	 * One primary action, and no others (§3). A Viewer cannot edit, trash or re-share a memory
	 * somebody else wrote, so none of those controls exist here to be mis-tapped.
	 */

	let entry = $state<MirrorEntry | null>(null);
	let writerName = $state('');
	let failed = $state(false);

	$effect(() => {
		const id = page.params.id;
		if (!id) {
			failed = true;
			return;
		}
		// A miss is "not in this device's mirror", which covers gone, never-visible and
		// not-pulled-yet alike. Kind copy, never a crash: following an old link is not a mistake.
		getEntry(id)
			.then(async (found) => {
				if (found === undefined) {
					failed = true;
					return;
				}
				entry = found;
				writerName = (await cachedJournal(found.journal_id))?.journaler_display_name ?? '';
			})
			.catch(() => (failed = true));
	});

	const occurred = $derived(entry === null ? null : memoryDateSummary(entry));
</script>

<svelte:head><title>{strings.titles.entry}</title></svelte:head>

{#if entry}
	<article class="mt-4" data-testid="viewer-entry-read">
		<!-- The question that sparked it, as quiet context above the title: a memory reads
			 differently when you can see what was asked. Absent entirely when nothing sparked it. -->
		{#if entry.answered_prompt_text}
			<p class="text-neutral-600" data-testid="viewer-entry-sparked">
				{strings.viewer.readSparkedBy}
				<span class="italic">{entry.answered_prompt_text}</span>
			</p>
		{/if}

		<h1 class="mt-1 text-2xl font-semibold">{entryHeading(entry)}</h1>

		{#if occurred}
			<p class="mt-1 text-neutral-600" data-testid="viewer-entry-occurred">{occurred}</p>
		{/if}

		<!-- pre-wrap so the writer's own paragraph breaks survive exactly as typed. -->
		<p
			class="mt-6 text-lg leading-relaxed break-words whitespace-pre-wrap"
			data-testid="viewer-entry-body"
		>
			{entry.body}
		</p>

		{#if writerName}
			<a
				class="mt-8 flex min-h-touch-lg w-full items-center justify-center rounded-2xl bg-neutral-900 px-6 text-xl font-semibold text-white"
				href="{resolve('/ask')}?about={entry.id}"
				data-testid="viewer-entry-ask"
			>
				{strings.viewer.readAskAction(writerName)}
			</a>
		{/if}
	</article>
{:else if failed}
	<div class="mt-4" data-testid="viewer-entry-error">
		<p>{strings.viewer.readMissing}</p>
		<a class="mt-4 inline-flex min-h-touch items-center underline" href={resolve('/feed')}>
			{strings.viewer.readBack}
		</a>
	</div>
{:else}
	<p class="mt-4" data-testid="viewer-entry-loading">{strings.errors.loading}</p>
{/if}
