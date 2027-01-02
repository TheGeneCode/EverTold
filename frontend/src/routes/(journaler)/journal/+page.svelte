<script lang="ts">
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { resolve } from '$app/paths';
	import { entryBadge, entryHeading, entryPreview } from '#lib/journaler/entryDisplay.ts';
	import { openOwnJournal } from '#lib/journaler/ownJournal.ts';
	import type { MirrorEntry } from '#lib/sync/db.ts';
	import { engine } from '#lib/sync/engine.ts';
	import { restoreEntry, windowEntries } from '#lib/sync/entries.ts';
	import { MIRROR_WINDOW } from '#lib/sync/mirror.ts';
	import ShowOlderButton from '#lib/components/ShowOlderButton.svelte';
	import { strings } from '#lib/strings.ts';

	let entries = $state<MirrorEntry[]>([]);
	let hasMore = $state(false);
	// How many stories the screen asks for. Widened by "Show older stories", kept across a
	// background refresh so a sync tick never snaps the list back to its first screenful.
	let limit = $state(MIRROR_WINDOW);
	let loading = $state(true);
	let failed = $state(false);
	let announcement = $state('');
	let lookingFor = $state('');
	let journalId = $state<string | null>(null);

	const isTrash = $derived(page.url.searchParams.get('view') === 'trash');

	// The mirror is the render source, so this list is the same code path online and off. It
	// already sorts written-newest-first (a just-written entry has no occurred date and would
	// otherwise sink below every dated memory) and already filters out the trash. Windowed: it
	// reads one screenful off the index, never the whole journal.
	//
	// A sync tick and a "Show older stories" tap can both have a read in flight, and a
	// narrower one settling last would shrink the list under the reader — hence the token, same
	// reasoning as the feed's `loadToken`.
	let refreshToken = 0;
	async function refresh(id: string, trash: boolean): Promise<void> {
		const token = ++refreshToken;
		const found = await windowEntries(id, { trashed: trash, limit });
		if (token !== refreshToken) return;
		entries = found.items;
		hasMore = found.has_more;
	}

	function showOlder(): void {
		limit += MIRROR_WINDOW;
		const id = journalId;
		if (id !== null) void refresh(id, isTrash);
	}

	$effect(() => {
		// Re-runs when the view flips between the journal and the trash.
		const trash = isTrash;
		// The journal and the trash are different lists; each opens at its first screenful.
		limit = MIRROR_WINDOW;
		loading = true;
		failed = false;

		void openOwnJournal({
			onJournal: (id) => {
				journalId = id;
				return refresh(id, trash);
			},
			onFailed: () => (failed = true),
			onSettled: () => (loading = false)
		});
	});

	// A background sync can land entries with no tap from the reader — the first pull after a
	// claim arriving a beat behind this screen, same as here. Without this the list would be
	// whatever the mirror happened to hold at mount and would never correct itself, the same
	// reason My Questions subscribes.
	$effect(() =>
		engine.subscribe(() => {
			const id = journalId;
			if (id !== null) void refresh(id, isTrash);
		})
	);

	async function restore(entry: MirrorEntry): Promise<void> {
		try {
			await restoreEntry(entry.id);
			entries = entries.filter((candidate) => candidate.id !== entry.id);
			announcement = strings.journal.restored;
		} catch {
			announcement = strings.errors.generic;
		}
	}

	function writtenOn(entry: MirrorEntry): string {
		return strings.journal.writtenOn(new Date(entry.created_at).toLocaleDateString());
	}

	/**
	 * The writer's real doorway into search: they are already on the screen that lists their
	 * stories when they realise they cannot see the one they want.
	 *
	 * The words travel in the URL and `/find` runs them on arrival, so the field hands over a
	 * result rather than a second empty box with the same words in it.
	 */
	async function find(event: SubmitEvent): Promise<void> {
		event.preventDefault();
		const trimmed = lookingFor.trim();
		if (trimmed === '') return;
		await goto(resolve(`/(journaler)/find?q=${encodeURIComponent(trimmed)}`));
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

{#if !isTrash}
	<!-- Not in the trash view: nothing there is a story anybody is looking for yet. -->
	<form class="mt-6 flex flex-col gap-2" onsubmit={find}>
		<label class="text-lg" for="journal-search-field">{strings.search.journalFieldLabel}</label>
		<input
			id="journal-search-field"
			type="search"
			inputmode="search"
			enterkeyhint="search"
			autocomplete="off"
			class="min-h-touch-lg w-full rounded-2xl border-2 border-neutral-400 px-4 text-xl"
			placeholder={strings.search.placeholder}
			bind:value={lookingFor}
			data-testid="journal-search-field"
		/>
	</form>
{/if}

{#if loading}
	<p class="mt-4" data-testid="journal-loading" data-busy>{strings.errors.loading}</p>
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
				href={resolve('/(journaler)/write')}
			>
				{strings.journal.emptyAction}
			</a>
		{/if}
	</div>
{:else}
	<!-- Generous vertical gaps (§4): a tremor must not turn "open" into "open the next one". -->
	<ul class="mt-6 flex flex-col gap-5" data-testid="journal-list">
		{#each entries as entry (entry.id)}
			{const badge = $derived(entryBadge(entry))}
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
					<!-- Opposite edges of the card, not side by side (§4): a tremor aiming for one must
						 not land on the other. Wraps rather than overflows at the largest text sizes. -->
					<div class="mt-3 flex flex-wrap justify-between gap-x-8 gap-y-3">
						<a
							class="inline-flex min-h-touch items-center underline"
							href={resolve('/(journaler)/entries/[id]', { id: entry.id })}
						>
							{strings.journal.open}
						</a>
						<a
							class="inline-flex min-h-touch items-center underline"
							href={resolve('/(journaler)/entries/[id]/edit', { id: entry.id })}
							data-testid="journal-entry-edit"
						>
							{strings.journal.edit}
						</a>
					</div>
				{/if}
			</li>
		{/each}
	</ul>
	{#if hasMore}
		<ShowOlderButton onclick={showOlder} testid="journal-show-older" />
	{/if}
{/if}
