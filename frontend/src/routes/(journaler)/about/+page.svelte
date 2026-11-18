<script lang="ts">
	import FactForm from '#lib/components/FactForm.svelte';
	import { SLOTS, summarize, type SlotId } from '#lib/journaler/factSlots.ts';
	import { ownDisplayName, ownJournalId } from '#lib/journaler/ownJournal.ts';
	import type { MirrorFact } from '#lib/sync/db.ts';
	import { engine } from '#lib/sync/engine.ts';
	import { listFacts } from '#lib/sync/facts.ts';
	import { strings } from '#lib/strings.ts';

	/**
	 * "About you" — the one screen where an elder tells the app who is in their life.
	 *
	 * Reached from the Settings sheet, not a fifth bottom tab: the tab bar is the elder's whole
	 * map of the app (UX-PRINCIPLES §2), and this is somewhere they visit once rather than
	 * somewhere they live.
	 *
	 * Entirely mirror-backed, exactly like My questions: `listFacts` never touches the network
	 * and `FactForm` writes through the outbox, so the whole screen works with no connection.
	 */

	let journalId = $state<string | null>(null);
	let journalerName = $state('');
	let facts = $state<MirrorFact[]>([]);
	let slot = $state<SlotId>('birth');
	let loading = $state(true);
	let failed = $state(false);

	$effect(() => {
		// Cache first, same reasoning as Home and Write: an elder may open this with no signal.
		ownJournalId()
			.then((id) => {
				if (id === null) {
					failed = true;
					return;
				}
				journalId = id;
				return refresh(id);
			})
			.catch(() => (failed = true))
			.finally(() => (loading = false));
	});

	// Never gates the screen: a nameless form still records every year and place, and the name
	// only matters to the one `self` fact, which already knows its own if it exists.
	$effect(() => {
		ownDisplayName()
			.then((name) => (journalerName = name))
			.catch(() => {});
	});

	// A background sync can land facts with no tap from the writer — a Steward filling some in
	// from their own screen, or the first pull after a claim. Without this the read-back list
	// would be whatever the mirror held at mount and would never correct itself.
	$effect(() =>
		engine.subscribe(() => {
			const id = journalId;
			if (id !== null) void refresh(id);
		})
	);

	async function refresh(id: string): Promise<void> {
		facts = await listFacts(id);
	}

	function reload(): void {
		const id = journalId;
		if (id !== null) void refresh(id);
	}
</script>

<svelte:head><title>{strings.titles.about}</title></svelte:head>

<h1 class="mt-4 text-2xl font-semibold">{strings.facts.title}</h1>
<p class="mt-2 text-neutral-700">{strings.facts.intro}</p>

{#if loading}
	<p class="mt-4" data-testid="about-loading">{strings.errors.loading}</p>
{:else if failed}
	<p class="mt-4" data-testid="about-error">{strings.errors.offline}</p>
{:else if journalId}
	<section class="mt-6">
		<FactForm {journalId} {facts} {journalerName} bind:slot onSaved={reload} />
	</section>

	<!-- What makes a second visit useful rather than an interrogation: the answers already
		 given, each with a way straight back to the card that holds it. -->
	<section class="mt-10">
		<h2 class="text-xl font-semibold">{strings.facts.knownHeading}</h2>
		{#if facts.length === 0}
			<p class="mt-2 text-neutral-700" data-testid="about-known-empty">
				{strings.facts.knownEmpty}
			</p>
		{:else}
			<ul class="mt-4 flex flex-col gap-4" data-testid="about-known">
				{#each SLOTS as definition (definition.id)}
					<li
						class="rounded-2xl border border-neutral-300 p-4"
						data-testid="about-known-{definition.id}"
					>
						<p class="text-neutral-600">{definition.summaryLabel}</p>
						<p class="mt-1 text-lg" data-testid="about-known-value">
							{summarize(definition, facts)}
						</p>
						<button
							type="button"
							class="mt-2 inline-flex min-h-touch items-center underline"
							onclick={() => (slot = definition.id)}
							data-testid="about-change-{definition.id}"
						>
							{strings.facts.change}
						</button>
					</li>
				{/each}
			</ul>
		{/if}
	</section>
{/if}
