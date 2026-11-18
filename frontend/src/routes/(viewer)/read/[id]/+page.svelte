<script lang="ts">
	import { page } from '$app/state';
	import { resolve } from '$app/paths';
	import type { PromptVisibility } from '#lib/api/prompts.ts';
	import AskVisibilityChoice from '#lib/components/AskVisibilityChoice.svelte';
	import HighlightedBody from '#lib/components/HighlightedBody.svelte';
	import PromptComposer from '#lib/components/PromptComposer.svelte';
	import ReactionBar from '#lib/components/ReactionBar.svelte';
	import ReactionSentences from '#lib/components/ReactionSentences.svelte';
	import { downloadArchive, entryExportUrl } from '#lib/api/export.ts';
	import { entryHeading, memoryDateSummary } from '#lib/journaler/entryDisplay.ts';
	import { strings } from '#lib/strings.ts';
	import { db, type MirrorEntry } from '#lib/sync/db.ts';
	import { engine } from '#lib/sync/engine.ts';
	import { getEntry } from '#lib/sync/entries.ts';
	import { cachedJournal } from '#lib/sync/journals.ts';
	import { publicQuestionsAbout } from '#lib/sync/mirror.ts';
	import { askQuestion } from '#lib/sync/prompts.ts';
	import { readAuth } from '#lib/sync/session.ts';
	import { familyQuestions, type FamilyQuestion } from '#lib/viewer/publicQuestions.ts';

	/**
	 * The Viewer's reading view.
	 *
	 * It lives at `/read/[id]` rather than `/entries/[id]`: route groups do not change the URL,
	 * so a second `entries/[id]` page would collide with the Journaler's at the same path. The
	 * separate path is also the honest one — this screen owns nothing, and the Journaler's does.
	 *
	 * One primary action, and no others (§3). A Viewer cannot edit, trash or re-share a memory
	 * somebody else wrote, so none of those controls exist here to be mis-tapped. The one action
	 * is asking a follow-up, and it happens *here* rather than on another screen: "tap Ask →
	 * type → Send" with no navigation is one fewer place to get lost.
	 */

	let entry = $state<MirrorEntry | null>(null);
	let writerName = $state('');
	let personId = $state<string | null>(null);
	let asking = $state(false);
	let sent = $state(false);
	let askVisibility = $state<PromptVisibility>('public');
	let failed = $state(false);
	let familyAsked = $state<FamilyQuestion[]>([]);

	// The initial load and an `engine.subscribe` tick can both have a `publicQuestionsAbout`
	// call in flight at once, and nothing guarantees they settle in the order they were issued
	// — same reasoning as `ReactionBar.svelte`'s own `refreshToken`. Without it a slower, now-
	// stale response could land after a faster later one and silently overwrite it.
	let familyAskedToken = 0;

	async function refreshFamilyAsked(
		entryId: string,
		writer: string,
		reader: string | null
	): Promise<void> {
		const token = ++familyAskedToken;
		const rows = await publicQuestionsAbout(db, entryId, reader);
		if (token === familyAskedToken) familyAsked = familyQuestions(rows, writer);
	}

	$effect(() => {
		const id = page.params.id;
		if (!id) {
			failed = true;
			return;
		}
		// A miss is "not in this device's mirror", which covers gone, never-visible and
		// not-pulled-yet alike. Kind copy, never a crash: following an old link is not a mistake.
		getEntry(id)
			.then(async (found) => {
				if (found === undefined) {
					failed = true;
					return;
				}
				entry = found;
				const [journal, auth] = await Promise.all([cachedJournal(found.journal_id), readAuth(db)]);
				writerName = journal?.journaler_display_name ?? '';
				personId = auth?.person_id ?? null;
				await refreshFamilyAsked(found.id, writerName, personId);
			})
			.catch(() => (failed = true));
	});

	// A background sync can land another Viewer's question with no tap from this reader, the
	// same reasoning as `(journaler)/questions/+page.svelte`'s subscription — without it the
	// list is whatever the mirror held at mount. Gated on `personId !== null`, not just on
	// `entry`: between `entry` being set and the initial load resolving `personId`, this
	// reader's own excludePersonId is still unknown, and a tick landing in that gap would
	// otherwise briefly echo the reader's own question back at them.
	$effect(() =>
		engine.subscribe(() => {
			const current = entry;
			if (current !== null && personId !== null) {
				void refreshFamilyAsked(current.id, writerName, personId);
			}
		})
	);

	const occurred = $derived(entry === null ? null : memoryDateSummary(entry));
	const canAsk = $derived(writerName !== '' && personId !== null);
	/** The words that led here, when a search did. Highlighted in the body, never shown as text. */
	const q = $derived(page.url.searchParams.get('q') ?? '');

	/**
	 * The composer keeps the typed words on a rejection and reports it itself, so this only has
	 * to let the failure through — swallowing it would clear the box and lose them.
	 */
	async function ask(text: string): Promise<void> {
		const current = entry;
		const person = personId;
		if (current === null || person === null) return;
		await askQuestion(current.journal_id, person, text, current.id, askVisibility);
		sent = true;
		// A second question is a fresh decision, not a continuation of the first — the composer
		// here deliberately stays open after a send, so the reset is what stops it silently
		// inheriting the first one's privacy.
		askVisibility = 'public';
	}

	let exportError = $state('');

	async function saveAsFile(): Promise<void> {
		if (entry === null) return;
		exportError = '';
		try {
			await downloadArchive(entryExportUrl(entry.id), 'memory.zip');
		} catch {
			exportError = strings.errors.generic;
		}
	}
</script>

<svelte:head><title>{strings.titles.entry}</title></svelte:head>

{#if entry}
	<article class="mt-4" data-print="entry" data-testid="viewer-entry-read">
		<!-- The question that sparked it, as quiet context above the title: a memory reads
			 differently when you can see what was asked. Absent entirely when nothing sparked it. -->
		{#if entry.answered_prompt_text}
			<p class="text-neutral-600" data-print="question" data-testid="viewer-entry-sparked">
				{strings.viewer.readSparkedBy}
				<span class="italic">{entry.answered_prompt_text}</span>
			</p>
		{/if}

		<h1 class="mt-1 text-2xl font-semibold">{entryHeading(entry)}</h1>

		{#if occurred}
			<p class="mt-1 text-neutral-600" data-print="date" data-testid="viewer-entry-occurred">
				{occurred}
			</p>
		{/if}

		<div data-print="body">
			<HighlightedBody text={entry.body} query={q} testId="viewer-entry-body" />
		</div>

		<!-- The print keepsake actions: printing the page as-is, or saving this one memory as
			 its own file. Both no-print — neither belongs on the paper it produces. -->
		<div class="no-print mt-6 flex flex-col gap-3">
			<button
				type="button"
				class="min-h-touch w-full rounded-xl border border-neutral-400"
				onclick={() => window.print()}
				data-testid="entry-print"
			>
				{strings.exportArchive.entryPrint}
			</button>
			<button
				type="button"
				class="min-h-touch w-full rounded-xl border border-neutral-400"
				onclick={saveAsFile}
				data-testid="entry-export"
			>
				{strings.exportArchive.entrySave}
			</button>
			{#if exportError}
				<p class="text-neutral-700" role="status">{exportError}</p>
			{/if}
		</div>

		<!-- Ungated: knowing what the family said does not depend on knowing what to call the
			 person who wrote it, and this list is the reaction bar's own feedback, so it must be
			 present whenever the bar is. The component already renders nothing when there are no
			 reactions, so an unreacted memory looks exactly as it does today. -->
		<ReactionSentences
			entryId={entry.id}
			youPersonId={personId}
			heading={strings.reactions.readHeading}
		/>

		{#if familyAsked.length > 0}
			<!-- Above Ask on purpose: seeing what has already been asked is what stops the fourth
				 identical question, and it only helps if it is read before the box is typed into.
				 Quiet styling — this is context, not the page's action (§3). -->
			<section class="no-print mt-8" data-testid="family-questions">
				<h2 class="text-xl font-semibold">{strings.viewer.familyQuestionsOnStory}</h2>
				<ul class="mt-3 flex flex-col gap-4">
					{#each familyAsked as question (question.id)}
						<li data-testid="family-question">
							<p class="text-neutral-600">
								{question.askerName
									? strings.viewer.familyQuestionAsker(question.askerName)
									: strings.viewer.familyQuestionAskerUnknown}
							</p>
							<p class="text-lg leading-relaxed">{question.text}</p>
							<p class="mt-1 text-neutral-600" data-testid="family-question-status">
								{question.status}
							</p>
						</li>
					{/each}
				</ul>
			</section>
		{/if}

		{#if canAsk && personId}
			<!-- Under the memory and above Ask. Ask is still the page's one *primary* action (§3);
				 a reaction is a quiet, instantly reversible aside, so it renders as outlined buttons
				 rather than a filled block and never navigates. `canAsk` is reused as the gate
				 because it already means "we know who this reader is and whose journal this is",
				 which is exactly what reacting needs too. -->
			<ReactionBar entryId={entry.id} {personId} {writerName} />

			<!-- A disclosure rather than a link: the question is about the story that is on screen,
				 so leaving the story to ask it would be the app losing the reader's place. -->
			{#if asking}
				<section class="no-print mt-8" data-testid="viewer-followup-section">
					<PromptComposer
						onsubmit={ask}
						context={null}
						label={strings.viewer.askLabel(writerName)}
						placeholder={strings.viewer.askPlaceholder}
						submitLabel={strings.viewer.askSubmit}
						testId="viewer-followup"
					/>
					<AskVisibilityChoice
						value={askVisibility}
						journalerName={writerName}
						onchange={(next) => (askVisibility = next)}
					/>
					{#if sent}
						<!-- §13: loud warm success, and the box stays open — asking a second thing is
							 the ordinary next move, not an unusual one. -->
						<p class="mt-3 text-lg" role="status" data-testid="viewer-followup-sent">
							{strings.viewer.askSent}
						</p>
					{/if}
				</section>
			{:else}
				<button
					type="button"
					class="no-print mt-8 flex min-h-touch-lg w-full items-center justify-center rounded-2xl bg-neutral-900 px-6 text-xl font-semibold text-white"
					onclick={() => (asking = true)}
					data-testid="viewer-entry-ask"
				>
					{strings.viewer.readAskAction(writerName)}
				</button>
			{/if}
		{/if}
	</article>
{:else if failed}
	<div class="mt-4" data-testid="viewer-entry-error">
		<p>{strings.viewer.readMissing}</p>
		<a class="mt-4 inline-flex min-h-touch items-center underline" href={resolve('/(viewer)/feed')}>
			{strings.viewer.readBack}
		</a>
	</div>
{:else}
	<p class="mt-4" data-testid="viewer-entry-loading">{strings.errors.loading}</p>
{/if}
