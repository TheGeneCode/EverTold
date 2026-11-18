<script lang="ts">
	import { resolve } from '$app/paths';
	import { fetchMe, type Person } from '#lib/api/auth.ts';
	import TodaysQuestion from '#lib/components/TodaysQuestion.svelte';
	import { entryHeading } from '#lib/journaler/entryDisplay.ts';
	import { ownJournalId } from '#lib/journaler/ownJournal.ts';
	import {
		HOME_LIMIT,
		reactionSentences,
		type ReactionSentence
	} from '#lib/reactions/sentences.ts';
	import { strings } from '#lib/strings.ts';
	import { db, type MirrorEntry, type MirrorReaction } from '#lib/sync/db.ts';
	import { engine } from '#lib/sync/engine.ts';
	import { listAllReactions } from '#lib/sync/reactions.ts';

	let person = $state<Person | null>(null);
	let journalId = $state<string | null>(null);
	let failed = $state(false);
	let settled = $state(false);

	interface RecentReactions {
		entryId: string;
		heading: string;
		sentences: ReactionSentence[];
	}

	let recent = $state<RecentReactions[]>([]);

	// Same out-of-order guard as `ReactionSentences.svelte`: the mount-time load and an
	// `engine.subscribe` tick can both have a read in flight at once.
	let recentRefreshToken = 0;

	async function refreshRecentReactions(): Promise<void> {
		const id = journalId;
		if (id === null) return;
		const token = ++recentRefreshToken;

		const [entries, reactions] = await Promise.all([
			db.entries.where('journal_id').equals(id).toArray(),
			listAllReactions()
		]);
		if (token !== recentRefreshToken) return;

		// Plain objects rather than `Map`: this is a one-shot local computation, never read
		// reactively, and `svelte/prefer-svelte-reactivity` flags a bare `Map` in a component
		// regardless — `SvelteMap` would be the wrong tool for data nothing ever re-renders from.
		const liveEntries: Record<string, MirrorEntry> = {};
		for (const entry of entries) {
			if (entry.is_deleted === 0) liveEntries[entry.id] = entry;
		}
		const byEntry: Record<string, MirrorReaction[]> = {};
		for (const row of reactions) {
			const entry = liveEntries[row.entry_id];
			if (entry === undefined) continue;
			(byEntry[row.entry_id] ??= []).push(row);
		}

		const groups = Object.entries(byEntry)
			.map(([entryId, rows]) => {
				const sentences = reactionSentences(rows);
				return {
					entryId,
					heading: entryHeading(liveEntries[entryId]),
					sentences,
					at: sentences[0].at
				};
			})
			.sort((a, b) => b.at.localeCompare(a.at))
			.slice(0, HOME_LIMIT);

		recent = groups.map(({ entryId, heading, sentences }) => ({ entryId, heading, sentences }));
	}

	$effect(() => {
		void refreshRecentReactions();
	});

	// Off the network entirely — same reasoning as `ownJournalId` below: Home already treats the
	// greeting as the one thing that needs the network, and this section must not become a second.
	$effect(() => engine.subscribe(() => void refreshRecentReactions()));

	$effect(() => {
		// The greeting is the one thing here that needs the network, and it is also the one
		// thing that can be done without: a nameless hello beats an error screen. Deliberately
		// does NOT set `failed` — see the journal gate below.
		fetchMe()
			.then((me) => (person = me))
			.catch(() => {});
	});

	$effect(() => {
		// Cache first, same reasoning as the Write page: the question card is the other screen
		// an elder reaches for with no connection. This is what the screen actually gates on —
		// with a journal id, Home works offline; without one there is nothing to show.
		ownJournalId()
			.then((id) => {
				if (id === null) failed = true;
				else journalId = id;
			})
			.catch(() => (failed = true))
			.finally(() => (settled = true));
	});
</script>

<svelte:head><title>{strings.titles.home}</title></svelte:head>

{#if journalId}
	<!-- Always rendered, name or no name. `fetchMe` is the one thing on this screen that needs
		 the network, and the effect above deliberately swallows its failure — but the heading
		 used to be inside an `{#if person}`, so what an offline (or merely slow) Home actually
		 showed was no heading at all rather than the nameless hello that reasoning promises.
		 a11y.spec.ts's "one main, one h1" sweep caught it on the phone projects. -->
	<h1 class="mt-4 text-2xl font-semibold">
		{person ? strings.home.greeting(person.display_name) : strings.home.greetingNoName}
	</h1>

	<section class="mt-6 rounded-xl border border-neutral-300 p-4" data-testid="question-slot">
		<h2 class="text-lg font-semibold">{strings.home.questionHeading}</h2>
		<div class="mt-2">
			<TodaysQuestion {journalId} />
		</div>
	</section>

	{#if recent.length > 0}
		<!-- §18: rendered only when there is something to show — an empty section would report
			 that nobody has reacted, which Home must never do. Above Write so the evidence that
			 the family is reading is loud, but still below Write's primary-action ranking (§3). -->
		<section class="mt-6" data-testid="home-reactions">
			<h2 class="text-lg font-semibold">{strings.reactions.homeHeading}</h2>
			<ul class="mt-2 flex flex-col gap-4">
				{#each recent as group (group.entryId)}
					<li>
						{#each group.sentences as sentence (sentence.personId)}
							<p class="text-xl" data-testid="reaction-sentence">{sentence.text}</p>
						{/each}
						<p class="mt-1 text-neutral-600">{strings.reactions.homeAbout(group.heading)}</p>
						<a
							class="mt-1 flex min-h-touch items-center underline"
							href={resolve('/(journaler)/entries/[id]', { id: group.entryId })}
							data-testid="home-reactions-open"
						>
							{strings.reactions.homeOpen}
						</a>
					</li>
				{/each}
			</ul>
		</section>
	{/if}

	<!-- Secondary, deliberately (UX-PRINCIPLES §7): today's question above is the one primary
		 action on this screen. Same testid and destination as before — only the styling changed,
		 so a Journaler who wants to start a blank entry still can. -->
	<a
		href={resolve('/(journaler)/write')}
		class="mt-6 flex min-h-touch items-center justify-center underline"
		data-testid="home-write"
	>
		{strings.home.write}
	</a>
{:else if settled && failed}
	<p class="mt-4" data-testid="home-error">{strings.errors.offline}</p>
{:else}
	<p class="mt-4" data-testid="home-loading">{strings.errors.loading}</p>
{/if}
