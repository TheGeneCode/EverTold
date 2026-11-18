<script lang="ts">
	import { reactionSentences } from '#lib/reactions/sentences.ts';
	import { strings } from '#lib/strings.ts';
	import type { MirrorReaction } from '#lib/sync/db.ts';
	import { engine } from '#lib/sync/engine.ts';
	import { listEntryReactions } from '#lib/sync/reactions.ts';

	/**
	 * Any reader's view of who reacted to one memory — "Jill sent a heart ❤️ and a hug 🫂",
	 * never a bare emoji. Mirror-only, so it is right on an offline boot.
	 */

	let {
		entryId,
		youPersonId = null,
		heading = strings.reactions.entryHeading
	}: { entryId: string; youPersonId?: string | null; heading?: string } = $props();

	let rows = $state<MirrorReaction[]>([]);

	// Two `$effect`s can both have a `listEntryReactions` call in flight at once (the initial
	// load and the `engine.subscribe` refresh), and nothing guarantees they settle in the order
	// they were issued — same reasoning as `ReactionBar.svelte`'s own `refreshToken`.
	let refreshToken = 0;

	async function refresh(): Promise<void> {
		const token = ++refreshToken;
		const found = await listEntryReactions(entryId);
		if (token === refreshToken) rows = found;
	}

	$effect(() => {
		void refresh();
	});

	// A reaction sent from another device must appear here without a reload.
	$effect(() => engine.subscribe(() => void refresh()));

	const sentences = $derived(reactionSentences(rows, { youPersonId }));
</script>

{#if sentences.length > 0}
	<!-- No `no-print`: unlike the reaction bar, who was moved by a memory belongs on the
		 keepsake. -->
	<section class="mt-6" data-print="reactions" data-testid="entry-reactions">
		<h2 class="text-lg font-semibold">{heading}</h2>
		{#each sentences as sentence (sentence.personId)}
			<p
				class="mt-2 text-xl"
				data-testid="reaction-sentence"
				data-mine={sentence.isYou ? 'true' : undefined}
			>
				{sentence.text}
			</p>
		{/each}
	</section>
{/if}
