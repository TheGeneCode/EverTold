<script lang="ts">
	import { page } from '$app/state';
	import { listAsks } from '#lib/api/asks.ts';
	import type { PromptVisibility } from '#lib/api/prompts.ts';
	import AskRow from '#lib/components/AskRow.svelte';
	import AlsoAskChoice from '#lib/components/AlsoAskChoice.svelte';
	import AskVisibilityChoice from '#lib/components/AskVisibilityChoice.svelte';
	import PromptComposer from '#lib/components/PromptComposer.svelte';
	import { entryHeading } from '#lib/journaler/entryDisplay.ts';
	import { strings } from '#lib/strings.ts';
	import { db, type MirrorEntry, type MirrorJournal, type MirrorPrompt } from '#lib/sync/db.ts';
	import { engine } from '#lib/sync/engine.ts';
	import { getEntry } from '#lib/sync/entries.ts';
	import { cachedJournals } from '#lib/sync/journals.ts';
	import { myAsks, publicQuestionsFor } from '#lib/sync/mirror.ts';
	import { uuidv7 } from '#lib/sync/ids.ts';
	import { askQuestion, editAsk, setAskWithdrawn } from '#lib/sync/prompts.ts';
	import { readAuth } from '#lib/sync/session.ts';
	import { alsoAskCandidates } from '#lib/tellings.ts';
	import { mergeAsks, type AskListItem } from '#lib/viewer/asks.ts';
	import { familyQuestions, type FamilyQuestion } from '#lib/viewer/publicQuestions.ts';
	import { readableJournals } from '#lib/viewer/selection.ts';
	import { selectedJournal } from '#lib/viewer/selectedJournal.svelte.ts';

	/**
	 * Asking a question, and seeing what became of the ones already asked.
	 *
	 * The write goes through `askQuestion`, which mirrors optimistically and queues an outbox
	 * op — so the send works with no connection and the words are never lost waiting for one.
	 * The list below it is mirror-first for the same reason, with `listAsks` supplying only the
	 * one thing the mirror cannot know: whether an answer is readable. That ordering is what
	 * stops the offline path ever claiming a private answer exists. A waiting row can be
	 * reworded or removed (with Undo) through `AskRow`, until the server marks it answered.
	 *
	 * Two responsibilities on one screen, so §7's one-primary-action rule is honoured by layout:
	 * the composer is first and above the fold, and the list sits below a separator as a place
	 * to look rather than a competing thing to do.
	 *
	 * Extra recipients: ticking other Journalers beneath the composer sends the same words to each
	 * as a separate linked prompt (one shared `telling_group_id`), one `askQuestion` per journal so
	 * it stays offline-safe. The list is hidden while asking about a story, which lives in one
	 * journal only.
	 */

	let personId = $state<string | null>(null);
	let journals = $state<MirrorJournal[]>([]);
	/**
	 * Read, never held. The shell's header switcher is the only "Whose journal?" control a
	 * Viewer ever meets, on this screen as on every other; a second copy here is what let the
	 * header name one grandparent while the composer addressed another.
	 */
	const journalId = $derived(selectedJournal.id);
	let aboutEntry = $state<MirrorEntry | null>(null);
	let asked = $state<AskListItem[]>([]);
	let familyWaiting = $state<FamilyQuestion[]>([]);
	let sent = $state(false);
	let askVisibility = $state<PromptVisibility>('public');
	/** The screen could not work out who to ask — distinct from having nobody to ask. */
	let loadFailed = $state(false);
	/**
	 * The last question taken back, held so Undo still works after a pull has tombstoned it out
	 * of the mirror.
	 */
	let removed = $state<MirrorPrompt | null>(null);

	const journal = $derived(journals.find((candidate) => candidate.id === journalId) ?? null);

	/**
	 * The story being asked about — but only while it belongs to the journal actually being
	 * asked. A `?about` naming a story in a journal this reader cannot ask into (their own,
	 * above all) would otherwise put one person's title above a question addressed to another,
	 * and switching the picker mid-compose would carry a stale entry id to the new recipient.
	 * Dropping it in both cases keeps the heading and the send telling the same story.
	 */
	const about = $derived(aboutEntry?.journal_id === journalId ? aboutEntry : null);

	let alsoAsk = $state<string[]>([]);
	const candidates = $derived(
		about === null && personId !== null ? alsoAskCandidates(journals, journalId, personId) : []
	);
	// Filtering through `candidates` drops a ticked journal that has just become the selected one
	// via the header switcher, so nobody is asked twice.
	const extraRecipients = $derived(candidates.filter((c) => alsoAsk.includes(c.journalId)));
	const visibilityName = $derived(
		journal === null
			? ''
			: strings.tellings.joinNames([
					journal.journaler_display_name,
					...extraRecipients.map((c) => c.name)
				])
	);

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
				const aboutJournal = journals.find((candidate) => candidate.id === entry?.journal_id);
				// Arriving from a story points the whole shell at that story's journal rather than
				// only this screen: the question must reach that writer, and a header still naming
				// somebody else above the composer is the disagreement this screen is fixing.
				if (aboutJournal !== undefined) selectedJournal.choose(aboutJournal.id);
				else selectedJournal.settle(journals);
			} catch {
				loadFailed = true;
			}
		})();
	});

	// The initial load, the shell switcher's journal change, and a send's own post-write refresh
	// can all have a `refreshAsked` call in flight at once, and nothing guarantees they settle in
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

	// The header switcher lives in the shell, so this screen has no `choose()` of its own to hang
	// the re-read on: track the shared selection instead and re-read whenever it changes — the
	// initial settle included, which is what loads the list at mount.
	$effect(() => {
		const person = personId;
		const target = selectedJournal.id;
		// `journals` is a dependency on purpose: `refreshAsked` needs it to name the journaler,
		// and it lands one await *after* `personId` does. Without it here the first run would
		// merge against an empty list and nothing would re-run it.
		if (person !== null && target !== null && journals.length > 0) void refreshAsked(person);
	});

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

	async function send(text: string): Promise<void> {
		const person = personId;
		const target = journalId;
		if (person === null || target === null) return;
		const extra = extraRecipients.map((c) => c.journalId);
		const group = extra.length > 0 ? uuidv7() : null;
		// Sequential on purpose: the outbox must hold the ops in this order so the server sees
		// the group's first prompt before the rest.
		await askQuestion(target, person, text, about?.id ?? null, askVisibility, group);
		for (const other of extra) await askQuestion(other, person, text, null, askVisibility, group);
		alsoAsk = [];
		sent = true;
		// A second question is a fresh decision, not a continuation of the first.
		askVisibility = 'public';
		removed = null;
		await refreshAsked(person);
	}

	async function change(prompt: MirrorPrompt, text: string): Promise<void> {
		const person = personId;
		if (person === null) return;
		await editAsk(prompt.id, text);
		await refreshAsked(person);
	}

	async function remove(prompt: MirrorPrompt): Promise<void> {
		const person = personId;
		if (person === null) return;
		// `prompt` comes from the reactive `asked` array (via `AskRow`'s `item` prop), so it is a
		// $state proxy, not a plain object. `setAskWithdrawn` writes it straight into IndexedDB,
		// and Dexie structured-clones the row — a proxy fails that clone. `$state.snapshot` takes
		// a plain copy before it crosses that boundary.
		removed = await setAskWithdrawn($state.snapshot(prompt), true);
		await refreshAsked(person);
	}

	async function undoRemove(): Promise<void> {
		const person = personId;
		const target = removed;
		if (person === null || target === null) return;
		removed = null;
		// Same reasoning as `remove`: `removed` is itself `$state`, so its value is re-proxied on
		// assignment even though `setAskWithdrawn` returned a plain object.
		await setAskWithdrawn($state.snapshot(target), false);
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
			journalerName={visibilityName}
			onchange={(next) => (askVisibility = next)}
		/>
		<AlsoAskChoice {candidates} selected={alsoAsk} onchange={(next) => (alsoAsk = next)} />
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

		{#if removed}
			<p class="mt-3 text-lg" role="status" data-testid="ask-removed">
				{strings.viewer.askRemoved}
				<button
					class="ml-2 inline-flex min-h-touch items-center underline"
					onclick={undoRemove}
					data-testid="ask-removed-undo"
				>
					{strings.viewer.askRemoveUndo}
				</button>
			</p>
		{/if}

		{#if asked.length === 0}
			<!-- §18: teaches rather than reporting emptiness. -->
			<p class="mt-3 text-neutral-700" data-testid="asks-empty">{strings.viewer.asksEmpty}</p>
		{:else}
			<ul class="mt-4 flex flex-col gap-4" data-testid="asks-list">
				{#each asked as item (item.prompt.id)}
					<AskRow
						{item}
						onchange={(text) => change(item.prompt, text)}
						onremove={() => remove(item.prompt)}
					/>
				{/each}
			</ul>
		{/if}
	</section>
{/if}
