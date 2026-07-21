<script lang="ts">
	import { page } from '$app/state';
	import { resolve } from '$app/paths';
	import { fetchMe } from '$lib/api/auth';
	import { listEntries, restoreEntry, type Entry } from '$lib/api/entries';
	import { listJournals } from '$lib/api/journals';
	import { entryBadge, entryHeading, entryPreview } from '$lib/journaler/entryDisplay';
	import { strings } from '$lib/strings';

	let entries = $state<Entry[]>([]);
	let loading = $state(true);
	let failed = $state(false);
	let announcement = $state('');

	const isTrash = $derived(page.url.searchParams.get('view') === 'trash');

	$effect(() => {
		// Re-runs when the view flips between the journal and the trash.
		const trash = isTrash;
		loading = true;
		failed = false;

		Promise.all([fetchMe(), listJournals()])
			.then(([me, journals]) => {
				const own = journals.find((candidate) => candidate.journaler_person_id === me.id);
				if (!own) {
					failed = true;
					return;
				}
				// "written" order, not the default memory timeline: a just-written entry has no
				// occurred date and would otherwise sink below every dated memory.
				return listEntries(own.id, trash ? { status: 'trashed' } : { order: 'written' }).then(
					(found) => {
						entries = found;
					}
				);
			})
			.catch(() => (failed = true))
			.finally(() => (loading = false));
	});

	async function restore(entry: Entry): Promise<void> {
		try {
			await restoreEntry(entry.id);
			entries = entries.filter((candidate) => candidate.id !== entry.id);
			announcement = strings.journal.restored;
		} catch {
			announcement = strings.errors.generic;
		}
	}

	function writtenOn(entry: Entry): string {
		return strings.journal.writtenOn(new Date(entry.created_at).toLocaleDateString());
	}
</script>

<svelte:head><title>{isTrash ? strings.titles.trash : strings.titles.journal}</title></svelte:head>

<h1 class="mt-4 text-2xl font-semibold">
	{isTrash ? strings.journal.trashTitle : strings.journal.title}
</h1>

{#if isTrash}
	<p class="mt-2 text-neutral-700">{strings.journal.trashExplain}</p>
{/if}

<p class="sr-only" role="status" aria-live="polite" data-testid="journal-announcement">
	{announcement}
</p>

{#if loading}
	<p class="mt-4" data-testid="journal-loading">{strings.errors.loading}</p>
{:else if failed}
	<p class="mt-4" data-testid="journal-error">{strings.errors.offline}</p>
{:else if entries.length === 0}
	<div class="mt-8 text-center" data-testid="journal-empty">
		{#if isTrash}
			<p class="text-lg">{strings.journal.trashEmpty}</p>
		{:else}
			<!-- §18: the empty state teaches rather than just reporting emptiness. -->
			<p class="text-lg">{strings.journal.empty}</p>
			<a
				class="mt-6 inline-flex min-h-touch-lg items-center rounded-2xl bg-neutral-900 px-6 text-xl font-semibold text-white"
				href={resolve('/write')}
			>
				{strings.journal.emptyAction}
			</a>
		{/if}
	</div>
{:else}
	<!-- Generous vertical gaps (§4): a tremor must not turn "open" into "open the next one". -->
	<ul class="mt-6 flex flex-col gap-5" data-testid="journal-list">
		{#each entries as entry (entry.id)}
			{@const badge = entryBadge(entry)}
			<li class="rounded-2xl border border-neutral-300 p-5" data-testid="journal-entry">
				<div class="flex flex-wrap items-baseline gap-3">
					<h2 class="text-xl font-semibold">{entryHeading(entry)}</h2>
					{#if badge}
						<span
							class="rounded-full bg-neutral-200 px-3 py-1 text-base text-neutral-800"
							data-testid={badge.testId}
						>
							{badge.label}
						</span>
					{/if}
				</div>

				<p class="mt-2 break-words text-neutral-700">{entryPreview(entry)}</p>
				<p class="mt-1 text-neutral-600">{writtenOn(entry)}</p>

				{#if isTrash}
					<button
						type="button"
						class="mt-3 min-h-touch w-full rounded-xl border border-neutral-400"
						onclick={() => restore(entry)}
						data-testid="entry-restore"
					>
						{strings.journal.restore}
					</button>
				{:else}
					<a
						class="mt-3 inline-flex min-h-touch items-center underline"
						href={resolve('/(journaler)/entries/[id]', { id: entry.id })}
					>
						{strings.journal.open}
					</a>
				{/if}
			</li>
		{/each}
	</ul>
{/if}
