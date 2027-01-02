<script lang="ts">
	import { resolve } from '$app/paths';
	import { composeFanout } from '#lib/api/prompts.ts';
	import PromptComposer from '#lib/components/PromptComposer.svelte';
	import { openOwnJournal } from '#lib/journaler/ownJournal.ts';
	import {
		promptAlsoAskedNote,
		promptAttribution,
		promptPrivacyNote,
		promptSourceLabel,
		promptStatusNote
	} from '#lib/journaler/promptDisplay.ts';
	import { buildContext, type FactContext } from '#lib/prompts/facts.ts';
	import { db, type MirrorPrompt } from '#lib/sync/db.ts';
	import { engine } from '#lib/sync/engine.ts';
	import { getEntry } from '#lib/sync/entries.ts';
	import { confirmedFacts } from '#lib/sync/mirror.ts';
	import { composePrompt, listPile } from '#lib/sync/prompts.ts';
	import { strings } from '#lib/strings.ts';

	/**
	 * What is waiting for this writer, and a place to add their own.
	 *
	 * Entirely mirror-backed, like My Journal: `listPile` never touches the network, and
	 * `composePrompt` writes the mirror plus the outbox, so the whole screen works with no
	 * connection. Deliberately simple — every state a *Steward* cares about (answered, skipped,
	 * what is offered right now) is on their admin screen, not here. An elder needs one
	 * question at a time, not a dashboard.
	 */

	let journalId = $state<string | null>(null);
	let questions = $state<MirrorPrompt[]>([]);
	// The journal's own facts, so the composer can preview a personalized question with no
	// signal. Mirror-backed for the same reason the pile is: this screen must work offline.
	let context = $state<FactContext | null>(null);
	// Which follow-ups point at a story this device actually holds. A follow-up is about the
	// Journaler's own entry, so in practice it always will — but a link to a story that is not
	// in the mirror would open the "we could not find that" screen, which is worse than no link.
	let aboutInMirror = $state<Set<string>>(new Set());
	let loading = $state(true);
	let failed = $state(false);

	$effect(() => {
		// Cache first (see `openOwnJournal`): an elder may open this with no signal.
		void openOwnJournal({
			onJournal: (id) => {
				journalId = id;
				return refresh(id);
			},
			onFailed: () => (failed = true),
			onSettled: () => (loading = false)
		});
	});

	// A background sync can land questions with no tap from the reader — a Steward adding one,
	// or the first pull after a claim arriving a beat behind this screen. Without this the list
	// would be whatever the mirror happened to hold at mount and would never correct itself,
	// which is the same reason `TodaysQuestion` subscribes.
	$effect(() =>
		engine.subscribe(() => {
			const id = journalId;
			if (id !== null) void refresh(id);
		})
	);

	async function refresh(id: string): Promise<void> {
		const [pile, facts] = await Promise.all([listPile(id), confirmedFacts(db, id)]);
		questions = pile;
		context = buildContext(facts);

		const aboutIds = [
			...new Set(
				pile
					.map((prompt) => prompt.about_entry_id)
					.filter((entryId): entryId is string => entryId !== null)
			)
		];
		const found = await Promise.all(aboutIds.map((entryId) => getEntry(entryId)));
		aboutInMirror = new Set(aboutIds.filter((_unused, index) => found[index] !== undefined));
	}

	async function compose(text: string): Promise<void> {
		const id = journalId;
		if (id === null) return;
		await composePrompt(id, text);
		await refresh(id);
	}

	/**
	 * Online-only, deliberately (phase 6): a fan-out expands against the collection as it stands
	 * on the server right now and writes every question in one transaction, so an outbox replay
	 * would queue against a list nobody previewed. The composer disables the button while
	 * offline rather than letting this fail after the tap.
	 */
	async function fanout(text: string): Promise<void> {
		const id = journalId;
		if (id === null) return;
		await composeFanout(id, text);
		await refresh(id);
	}
</script>

<svelte:head><title>{strings.titles.questions}</title></svelte:head>

<h1 class="mt-4 text-2xl font-semibold">{strings.prompts.myQuestionsTitle}</h1>
<p class="mt-2 text-neutral-700">{strings.prompts.myQuestionsIntro}</p>

{#if loading}
	<p class="mt-4" data-testid="questions-loading" data-busy>{strings.errors.loading}</p>
{:else if failed}
	<p class="mt-4" data-testid="questions-error">{strings.errors.offline}</p>
{:else}
	{#if questions.length === 0}
		<p class="mt-6 text-lg" data-testid="questions-empty">{strings.prompts.myQuestionsEmpty}</p>
	{:else}
		<!-- Generous gaps (§4): a tremor must not turn one question's link into the next one's. -->
		<ul class="mt-6 flex flex-col gap-5" data-testid="questions-list">
			{#each questions as question (question.id)}
				{const note = $derived(promptStatusNote(question))}
				{const attribution = $derived(promptAttribution(question))}
				{const privacyNote = $derived(promptPrivacyNote(question))}
				{const alsoAsked = $derived(promptAlsoAskedNote(question))}
				<li class="rounded-2xl border border-neutral-300 p-5" data-testid="question-row">
					<!-- Who asked, above the words: a question reads differently when you can see
						 whose voice it is in. Falls back to "the app or my family" when the server has
						 not named anybody — an offline-composed row has no name on it yet. Two testids
						 rather than one, so a spec can tell "we named them" from "we could not". -->
					{#if attribution}
						<p class="text-neutral-600" data-testid="question-attribution">{attribution}</p>
					{:else}
						<p class="text-neutral-600" data-testid="question-source">
							{promptSourceLabel(question)}
						</p>
					{/if}

					<p class="mt-1 text-xl leading-relaxed" data-testid="question-text">
						{question.rendered_text}
					</p>

					{#if question.about_entry_id && aboutInMirror.has(question.about_entry_id)}
						<a
							class="mt-2 inline-flex min-h-touch items-center underline"
							href={resolve('/(journaler)/entries/[id]', { id: question.about_entry_id })}
							data-testid="question-about"
						>
							{strings.prompts.aboutAnEntry}
						</a>
					{/if}
					{#if note}
						<p class="mt-1 text-neutral-600" data-testid="question-note">{note}</p>
					{/if}
					{#if privacyNote}
						<p class="mt-1 text-neutral-600" data-testid="question-privacy-note">{privacyNote}</p>
					{/if}
					{#if alsoAsked}
						<p class="mt-1 text-neutral-600" data-testid="question-also-asked">{alsoAsked}</p>
					{/if}
					<!-- A link, not a button: the composer below is this screen's one primary
						 action (§7), and each question is a way *out* of this screen rather than a
						 competing call to action. -->
					<a
						class="mt-3 inline-flex min-h-touch items-center underline"
						href={resolve(`/(journaler)/write?prompt=${question.id}`)}
						data-testid="question-answer"
					>
						{strings.prompts.answerThis}
					</a>
				</li>
			{/each}
		</ul>
	{/if}

	<section class="mt-8">
		<PromptComposer
			onsubmit={compose}
			onfanout={fanout}
			{context}
			voice="self"
			testId="questions-composer"
		/>
	</section>
{/if}
