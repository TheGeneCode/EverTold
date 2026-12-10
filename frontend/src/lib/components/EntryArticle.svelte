<script lang="ts">
	import type { Snippet } from 'svelte';
	import { attachmentsOfKind } from '#lib/api/attachments.ts';
	import AudioAttachment from '#lib/components/AudioAttachment.svelte';
	import PhotoList from '#lib/components/PhotoList.svelte';
	import HighlightedBody from '#lib/components/HighlightedBody.svelte';
	import { entryBadge, entryHeading, memoryDateSummary } from '#lib/journaler/entryDisplay.ts';
	import { strings } from '#lib/strings.ts';
	import type { MirrorEntry } from '#lib/sync/db.ts';
	import { audioAttachments } from '#lib/voice/transcript.ts';

	interface Props {
		entry: MirrorEntry;
		/** The search words that led here, highlighted in the body. */
		query: string;
		/** Differs per role on purpose: second person for the writer, third for a reader. */
		sparkedByLabel: string;
		/** Draft/private/custom badges are the Journaler's business only. */
		showBadge?: boolean;
		testIds: { article: string; body: string; sparked?: string; occurred?: string };
		/** Each page's own content, in its own order, after the body. */
		children: Snippet;
	}

	let { entry, query, sparkedByLabel, showBadge = false, testIds, children }: Props = $props();

	const badge = $derived(showBadge ? entryBadge(entry) : null);
	const occurred = $derived(memoryDateSummary(entry));
	const recordings = $derived(audioAttachments(entry));
	const photos = $derived(attachmentsOfKind(entry, 'photo'));
</script>

<article class="mt-4" data-print="entry" data-testid={testIds.article}>
	<!-- The question that sparked it, as quiet context above the title: a memory reads
		 differently when you can see what was asked. Absent entirely when nothing sparked it. -->
	{#if entry.answered_prompt_text}
		<p class="text-neutral-600" data-print="question" data-testid={testIds.sparked}>
			{sparkedByLabel}
			<span class="italic">{entry.answered_prompt_text}</span>
		</p>
	{/if}

	<div class="mt-1 flex flex-wrap items-baseline gap-3">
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
		<p class="mt-1 text-neutral-600" data-print="date" data-testid={testIds.occurred}>
			{occurred}
		</p>
	{/if}

	<div data-print="body">
		<HighlightedBody text={entry.body} {query} testId={testIds.body} />
	</div>

	<PhotoList {photos} />

	{#if recordings.length > 0}
		<section aria-label={strings.voice.recordingsLabel} class="mt-6 flex flex-col gap-4">
			{#each recordings as recording (recording.id)}
				<AudioAttachment attachment={recording} />
			{/each}
		</section>
	{/if}

	{@render children()}
</article>
