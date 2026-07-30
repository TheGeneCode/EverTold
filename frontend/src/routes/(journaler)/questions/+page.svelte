<script lang="ts">
	import { resolve } from '$app/paths';
	import { composeFanout } from '$lib/api/prompts';
	import PromptComposer from '$lib/components/PromptComposer.svelte';
	import { ownJournalId } from '$lib/journaler/ownJournal';
	import { promptSourceLabel, promptStatusNote } from '$lib/journaler/promptDisplay';
	import { buildContext, type FactContext } from '$lib/prompts/facts';
	import { db, type MirrorPrompt } from '$lib/sync/db';
	import { engine } from '$lib/sync/engine';
	import { confirmedFacts } from '$lib/sync/mirror';
	import { composePrompt, listPile } from '$lib/sync/prompts';
	import { strings } from '$lib/strings';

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
	let loading = $state(true);
	let failed = $state(false);

	$effect(() => {
		// Cache first, same reasoning as Home and Write: this is a screen an elder may open
		// with no signal.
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
	<p class="mt-4" data-testid="questions-loading">{strings.errors.loading}</p>
{:else if failed}
	<p class="mt-4" data-testid="questions-error">{strings.errors.offline}</p>
{:else}
	{#if questions.length === 0}
		<p class="mt-6 text-lg" data-testid="questions-empty">{strings.prompts.myQuestionsEmpty}</p>
	{:else}
		<!-- Generous gaps (§4): a tremor must not turn one question's link into the next one's. -->
		<ul class="mt-6 flex flex-col gap-5" data-testid="questions-list">
			{#each questions as question (question.id)}
				{@const note = promptStatusNote(question)}
				<li class="rounded-2xl border border-neutral-300 p-5" data-testid="question-row">
					<p class="text-xl leading-relaxed" data-testid="question-text">
						{question.rendered_text}
					</p>
					<p class="mt-2 text-neutral-600" data-testid="question-source">
						{promptSourceLabel(question)}
					</p>
					{#if note}
						<p class="mt-1 text-neutral-600" data-testid="question-note">{note}</p>
					{/if}
					<!-- A link, not a button: the composer below is this screen's one primary
						 action (§7), and each question is a way *out* of this screen rather than a
						 competing call to action. -->
					<a
						class="mt-3 inline-flex min-h-touch items-center underline"
						href={resolve(`/write?prompt=${question.id}`)}
						data-testid="question-answer"
					>
						{strings.prompts.answerThis}
					</a>
				</li>
			{/each}
		</ul>
	{/if}

	<section class="mt-8">
		<PromptComposer onsubmit={compose} onfanout={fanout} {context} testId="questions-composer" />
	</section>
{/if}
