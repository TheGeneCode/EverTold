<script lang="ts">
	import { page } from '$app/state';
	import { resolve } from '$app/paths';
	import { listAsks } from '$lib/api/asks';
	import type { PromptVisibility } from '$lib/api/prompts';
	import AskVisibilityChoice from '$lib/components/AskVisibilityChoice.svelte';
	import PromptComposer from '$lib/components/PromptComposer.svelte';
	import { entryHeading } from '$lib/journaler/entryDisplay';
	import { strings } from '$lib/strings';
	import { db, type MirrorEntry, type MirrorJournal } from '$lib/sync/db';
	import { engine } from '$lib/sync/engine';
	import { getEntry } from '$lib/sync/entries';
	import { cachedJournals } from '$lib/sync/journals';
	import { myAsks, publicQuestionsFor } from '$lib/sync/mirror';
	import { askQuestion } from '$lib/sync/prompts';
	import { readAuth } from '$lib/sync/session';
	import { askStatusLabel, mergeAsks, type AskListItem } from '$lib/viewer/asks';
	import { familyQuestions, type FamilyQuestion } from '$lib/viewer/publicQuestions';
	import {
		pickSelectedJournal,
		readSelectedJournalId,
		readableJournals,
		writeSelectedJournalId
	} from '$lib/viewer/selection';

	/**
	 * Asking a question, and seeing what became of the ones already asked.
	 *
	 * The write goes through `askQuestion`, which mirrors optimistically and queues an outbox
	 * op — so the send works with no connection and the words are never lost waiting for one.
	 * The list below it is mirror-first for the same reason, with `listAsks` supplying only the
	 * one thing the mirror cannot know: whether an answer is readable. That ordering is what
	 * stops the offline path ever claiming a private answer exists.
	 *
	 * Two responsibilities on one screen, so §7's one-primary-action rule is honoured by layout:
	 * the composer is first and above the fold, and the list sits below a separator as a place
	 * to look rather than a competing thing to do.
	 */

	let personId = $state<string | null>(null);
	let journals = $state<MirrorJournal[]>([]);
	let journalId = $state<string | null>(null);
	let aboutEntry = $state<MirrorEntry | null>(null);
	let asked = $state<AskListItem[]>([]);
	let familyWaiting = $state<FamilyQuestion[]>([]);
	let sent = $state(false);
	let askVisibility = $state<PromptVisibility>('public');
	/** The screen could not work out who to ask — distinct from having nobody to ask. */
	let loadFailed = $state(false);

	const journal = $derived(journals.find((candidate) => candidate.id === journalId) ?? null);

	/**
	 * The story being asked about — but only while it belongs to the journal actually being
	 * asked. A `?about` naming a story in a journal this reader cannot ask into (their own,
	 * above all) would otherwise put one person's title above a question addressed to another,
	 * and switching the picker mid-compose would carry a stale entry id to the new recipient.
	 * Dropping it in both cases keeps the heading and the send telling the same story.
	 */
	const about = $derived(aboutEntry?.journal_id === journalId ? aboutEntry : null);

	$effect(() => {
		const requested = page.url.searchParams.get('about');
		void (async () => {
			try {
				const auth = await readAuth(db);
				// Not knowing who is asking is a failure, not an empty state: "there is nobody to
				// ask" would be a plain untruth to somebody whose family is right there.
				if (auth === null) {
					loadFailed = true;
					return;
				}
				personId = auth.person_id;

				journals = readableJournals(await cachedJournals(), auth.person_id);
				// A question about a story belongs to that story's journal, whatever the tab is
				// currently pointed at — otherwise it would reach the wrong person entirely.
				const entry = requested === null ? undefined : await getEntry(requested);
				aboutEntry = entry ?? null;
				journalId =
					journals.find((candidate) => candidate.id === entry?.journal_id)?.id ??
					pickSelectedJournal(journals, readSelectedJournalId())?.id ??
					null;

				await refreshAsked(auth.person_id);
			} catch {
				loadFailed = true;
			}
		})();
	});

	// The initial load, `choose()`'s journal switch, and a send's own post-write refresh can
	// all have a `refreshAsked` call in flight at once, and nothing guarantees they settle in
	// the order they were issued — same reasoning as `ReactionBar.svelte`'s own `refreshToken`.
	// Without it, switching the journal picker twice in quick succession could let the first
	// (now-stale) journal's read land after the second and silently show the wrong family list.
	let refreshToken = 0;

	/**
	 * Mirror first, server second. `listAsks` failing is the ordinary offline case, not an
	 * error worth telling anybody about: the list still renders, every answered question simply
	 * reads as answered with nothing to open.
	 *
	 * Also reads the family's public questions for the currently selected journal — the
	 * free-standing counterpart to `asked`, and the reason this function re-runs whenever
	 * `journalId` changes, not just at mount.
	 */
	async function refreshAsked(person: string): Promise<void> {
		const token = ++refreshToken;
		const target = journalId;
		const [prompts, resolved, familyRows] = await Promise.all([
			myAsks(db, person),
			listAsks()
				.then((asksPage) => asksPage.items)
				.catch(() => []),
			target === null ? Promise.resolve([]) : publicQuestionsFor(db, target, person)
		]);
		if (token !== refreshToken) return;
		asked = mergeAsks(prompts, resolved, journals);
		const journalerName =
			journals.find((candidate) => candidate.id === target)?.journaler_display_name ?? '';
		familyWaiting = target === null ? [] : familyQuestions(familyRows, journalerName);
	}

	// An answer that lands in a background sync — or in the pull the boot fired a moment ago,
	// which the mount read above races and usually wins — must reach this list without a
	// reload: "still waiting" under a question that has been answered is the one thing this
	// screen must never say. Same pattern as `read/[id]/+page.svelte`'s own subscription.
	$effect(() =>
		engine.subscribe(() => {
			const person = personId;
			if (person !== null) void refreshAsked(person);
		})
	);

	function choose(id: string): void {
		journalId = id;
		writeSelectedJournalId(id);
		if (personId !== null) void refreshAsked(personId);
	}

	async function send(text: string): Promise<void> {
		const person = personId;
		const target = journalId;
		if (person === null || target === null) return;
		await askQuestion(target, person, text, about?.id ?? null, askVisibility);
		sent = true;
		// A second question is a fresh decision, not a continuation of the first.
		askVisibility = 'public';
		await refreshAsked(person);
	}
</script>

<svelte:head><title>{strings.titles.ask}</title></svelte:head>

<h1 class="mt-4 text-2xl font-semibold">{strings.viewer.askTitle}</h1>

{#if about}
	<p class="mt-1 text-neutral-600" data-testid="ask-about">
		{strings.viewer.askAbout(entryHeading(about))}
	</p>
{/if}

{#if loadFailed}
	<p class="mt-4" data-testid="ask-error">{strings.errors.generic}</p>
{:else if journal === null}
	<p class="mt-4" data-testid="ask-nobody">{strings.viewer.askNobody}</p>
{:else}
	<!-- §19: a picker with one option is clutter a reader still has to think about. -->
	{#if journals.length > 1}
		<div class="mt-4 flex items-center gap-2">
			<label class="text-base text-neutral-700" for="ask-journal">
				{strings.viewer.switcherLabel}
			</label>
			<select
				id="ask-journal"
				class="min-h-touch rounded-xl border border-neutral-400 px-3"
				value={journalId}
				onchange={(event) => choose(event.currentTarget.value)}
				data-testid="ask-journal"
			>
				{#each journals as candidate (candidate.id)}
					<option value={candidate.id}>{candidate.journaler_display_name}</option>
				{/each}
			</select>
		</div>
	{/if}

	<section class="mt-6">
		<!-- `context={null}` and the default `onfanout={null}` are what make this the plain box:
			 no variable helper, no preview, and a fan-out template refused before it can be sent.
			 A Viewer cannot read life facts, so there is nothing to personalize against. -->
		<PromptComposer
			onsubmit={send}
			context={null}
			label={strings.viewer.askLabel(journal.journaler_display_name)}
			placeholder={strings.viewer.askPlaceholder}
			submitLabel={strings.viewer.askSubmit}
			testId="ask-composer"
		/>
		<AskVisibilityChoice
			value={askVisibility}
			journalerName={journal.journaler_display_name}
			onchange={(next) => (askVisibility = next)}
		/>
		{#if sent}
			<p class="mt-3 text-lg" role="status" data-testid="ask-status">{strings.viewer.askSent}</p>
		{/if}
	</section>

	{#if familyWaiting.length > 0 || asked.length > 0}
		<!-- Between the composer and "Questions you have asked": seeing what the family already
			 asked is what stops the duplicate this feature exists to stop, and it belongs here,
			 above the box, not below it. -->
		<section class="mt-8" data-testid="family-waiting">
			<h2 class="text-xl font-semibold">
				{strings.viewer.familyQuestionsWaiting(journal.journaler_display_name)}
			</h2>
			{#if familyWaiting.length > 0}
				<ul class="mt-3 flex flex-col gap-4">
					{#each familyWaiting as question (question.id)}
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
			{:else}
				<!-- A first-time reader meets one empty state (`asksEmpty`), not two — this only
					 shows once there is something to contrast it with. -->
				<p class="mt-3 text-neutral-700">{strings.viewer.familyQuestionsNoneWaiting}</p>
			{/if}
		</section>
	{/if}

	<hr class="mt-10 border-neutral-300" />

	<section class="mt-6">
		<h2 class="text-xl font-semibold">{strings.viewer.asksHeading}</h2>

		{#if asked.length === 0}
			<!-- §18: teaches rather than reporting emptiness. -->
			<p class="mt-3 text-neutral-700" data-testid="asks-empty">{strings.viewer.asksEmpty}</p>
		{:else}
			<ul class="mt-4 flex flex-col gap-4" data-testid="asks-list">
				{#each asked as item (item.prompt.id)}
					<li class="rounded-2xl border border-neutral-300 p-4" data-testid="ask-row">
						<p class="text-lg leading-relaxed" data-testid="ask-row-text">
							{item.prompt.rendered_text}
						</p>
						<p class="mt-1 text-neutral-600" data-testid="ask-row-status">
							{askStatusLabel(item.status, item.journalerName)}
						</p>
						<!-- Only an `answered` status carries an entry id, and only the server can
							 produce one. An answer written privately stays link-less forever, and the
							 asker is never told an entry exists. -->
						{#if item.status.kind === 'answered'}
							<a
								class="mt-2 inline-flex min-h-touch items-center underline"
								href={resolve('/(viewer)/read/[id]', { id: item.status.entryId })}
								data-testid="ask-row-open"
							>
								{strings.viewer.askOpenAnswer}
							</a>
						{/if}
					</li>
				{/each}
			</ul>
		{/if}
	</section>
{/if}
