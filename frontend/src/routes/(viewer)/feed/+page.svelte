<script lang="ts">
	import { resolve } from '$app/paths';
	import { strings } from '#lib/strings.ts';
	import { db, type MirrorJournal } from '#lib/sync/db.ts';
	import { engine } from '#lib/sync/engine.ts';
	import { listAllEntries } from '#lib/sync/entries.ts';
	import { cachedJournals } from '#lib/sync/journals.ts';
	import { readAuth } from '#lib/sync/session.ts';
	import { feedItems, highestRev, newCount, type FeedItem } from '#lib/viewer/feed.ts';
	import { markSeen, readSeenRev } from '#lib/viewer/readState.ts';
	import { readableJournals } from '#lib/viewer/selection.ts';

	/**
	 * Home: what the family has written, newest first.
	 *
	 * Reads the mirror, never a `/feed` endpoint. `pull` already delivers exactly the entries
	 * this person may see, so Home is a Dexie query plus a sort — and it works offline through
	 * the same code path rather than as a degraded mode.
	 */

	let items = $state<FeedItem[]>([]);
	let journals = $state<MirrorJournal[]>([]);
	let loading = $state(true);
	let failed = $state(false);

	const unread = $derived(newCount(items));
	const firstJournal = $derived(journals[0] ?? null);

	// The mount read and an `engine.subscribe` tick can both have a `load` in flight at once,
	// and nothing guarantees they settle in the order they were issued — same reasoning as
	// `ReactionBar.svelte`'s own `refreshToken`.
	let loadToken = 0;

	async function load(): Promise<void> {
		const token = ++loadToken;
		try {
			const auth = await readAuth(db);
			if (auth === null) {
				failed = true;
				return;
			}
			const [entries, allJournals, seenRev] = await Promise.all([
				listAllEntries(),
				cachedJournals(),
				readSeenRev(db)
			]);
			if (token !== loadToken) return;
			journals = readableJournals(allJournals, auth.person_id);
			items = feedItems(entries, allJournals, auth.person_id, seenRev);
			// Drawn from the items actually rendered, not from `entries`: the mirror also
			// holds this person's own journal, and a higher-rev entry of their own would mark
			// a sibling's unread memory as seen. Marked only once the list has been built for
			// the screen — the badge clears because they looked, not because the app opened —
			// and `markSeen` never lowers the watermark, so a stale tab settling later cannot
			// re-announce anything.
			await markSeen(db, highestRev(items));
		} catch {
			failed = true;
		} finally {
			loading = false;
		}
	}

	$effect(() => {
		void load();
	});

	// A memory shared while this screen is open must appear without a reload — and so must one
	// that arrives in the pull the boot fired a moment ago, which this mount read races and
	// usually wins. Without this, widening a memory's audience reaches the device but not the
	// screen until the reader navigates away and back. Same pattern as `ReactionBar.svelte`.
	$effect(() => engine.subscribe(() => void load()));
</script>

<svelte:head><title>{strings.titles.feed}</title></svelte:head>

<div class="mt-4 flex flex-wrap items-baseline gap-3">
	<h1 class="text-2xl font-semibold">{strings.viewer.feedTitle}</h1>
	{#if unread > 0}
		<span
			class="rounded-full bg-neutral-200 px-3 py-1 text-base text-neutral-800"
			data-testid="feed-new-count"
		>
			{strings.viewer.feedNewBadge(unread)}
		</span>
	{/if}
</div>

{#if loading}
	<p class="mt-4" data-testid="feed-loading">{strings.errors.loading}</p>
{:else if failed}
	<p class="mt-4" data-testid="feed-error">{strings.errors.offline}</p>
{:else if items.length === 0}
	<!-- §18: the empty state teaches rather than reporting emptiness. A reader who has been
		 given nothing yet is still pointed at the journal they can already open. -->
	<div class="mt-8 text-center" data-testid="feed-empty">
		<p class="text-lg">{strings.viewer.feedEmpty}</p>
		{#if firstJournal}
			<p class="mt-2 text-neutral-700">
				{strings.viewer.feedEmptyHint(firstJournal.journaler_display_name)}
			</p>
			<a
				class="mt-6 inline-flex min-h-touch-lg items-center rounded-2xl bg-neutral-900 px-6 text-xl font-semibold text-white"
				href={resolve('/(viewer)/journals/[id]', { id: firstJournal.id })}
			>
				{strings.viewer.feedEmptyAction}
			</a>
		{/if}
	</div>
{:else}
	<!-- Generous vertical gaps (§4): a tremor must not turn "open" into "open the next one". -->
	<ul class="mt-6 flex flex-col gap-5" data-testid="feed-list">
		{#each items as item (item.entryId)}
			<li>
				<a
					class="flex min-h-touch-lg flex-col justify-center rounded-2xl border border-neutral-300 p-5"
					href={resolve('/(viewer)/read/[id]', { id: item.entryId })}
					data-testid="feed-item"
				>
					<div class="flex flex-wrap items-baseline gap-3">
						<h2 class="text-xl font-semibold">{item.headline}</h2>
						{#if item.isNew}
							<span
								class="rounded-full bg-neutral-900 px-3 py-1 text-base text-white"
								data-testid="feed-item-new"
							>
								{strings.viewer.feedNewChip}
							</span>
						{/if}
					</div>
					<p class="mt-2 break-words text-neutral-700">{item.preview}</p>
					<p class="mt-1 text-neutral-600">{item.when}</p>
				</a>
			</li>
		{/each}
	</ul>
{/if}
