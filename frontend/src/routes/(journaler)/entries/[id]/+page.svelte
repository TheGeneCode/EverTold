<script lang="ts">
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { resolve } from '$app/paths';
	import EntryArticle from '#lib/components/EntryArticle.svelte';
	import EntryKeepsakeActions from '#lib/components/EntryKeepsakeActions.svelte';
	import OtherTellings from '#lib/components/OtherTellings.svelte';
	import ReactionSentences from '#lib/components/ReactionSentences.svelte';
	import { loadEntryForPage } from '#lib/journaler/entryPage.ts';
	import type { MirrorEntry } from '#lib/sync/db.ts';
	import { trashEntry } from '#lib/sync/entries.ts';
	import { strings } from '#lib/strings.ts';

	let entry = $state<MirrorEntry | null>(null);
	let failed = $state(false);
	let error = $state<string | null>(null);

	$effect(() => {
		void loadEntryForPage(page.params.id).then((found) => {
			if (found === null) failed = true;
			else entry = found;
		});
	});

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
</script>

<svelte:head><title>{strings.titles.entry}</title></svelte:head>

{#if entry}
	<EntryArticle
		{entry}
		query={q}
		sparkedByLabel={strings.prompts.answeringHeading}
		showBadge
		testIds={{ article: 'entry-read', body: 'entry-body-read' }}
	>
		<ReactionSentences entryId={entry.id} />

		<!-- Only once published: a Journaler writes their telling without reading the others
			 first (shared-questions plan, anchoring decision). -->
		{#if entry.status === 'published'}
			<OtherTellings {entry} />
		{/if}

		<a
			class="no-print mt-8 flex min-h-touch-lg w-full items-center justify-center rounded-2xl bg-neutral-900 px-6 text-xl font-semibold text-white"
			href={resolve('/(journaler)/entries/[id]/edit', { id: entry.id })}
			data-testid="entry-edit-link"
		>
			{strings.journal.edit}
		</a>

		<EntryKeepsakeActions entryId={entry.id} />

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
	</EntryArticle>
{:else if failed}
	<p class="mt-4" data-testid="entry-read-error">{strings.errors.generic}</p>
{:else}
	<p class="mt-4" data-testid="entry-read-loading" data-busy>{strings.errors.loading}</p>
{/if}
