<script lang="ts">
	import { page } from '$app/state';
	import { listPeople, type AdminPerson } from '#lib/api/admin.ts';
	import {
		composeJournalFanout,
		composeJournalPrompt,
		composeSharedQuestion,
		getJournal,
		listJournalPrompts,
		reorderPrompt,
		retirePrompt,
		setCadence
	} from '#lib/api/adminPrompts.ts';
	import { ApiError } from '#lib/api/client.ts';
	import { listJournalFacts } from '#lib/api/facts.ts';
	import type { Journal } from '#lib/api/journals.ts';
	import type { Prompt } from '#lib/api/prompts.ts';
	import {
		groupByState,
		movePrompt,
		reorderable,
		sourceLabel,
		stewardAlsoAskCandidates
	} from '#lib/admin/prompts.ts';
	import { reseedValue } from '#lib/admin/reseed.ts';
	import AlsoAskChoice from '#lib/components/AlsoAskChoice.svelte';
	import PromptComposer from '#lib/components/PromptComposer.svelte';
	import { buildContext, RELATIONS, type FactContext } from '#lib/prompts/facts.ts';
	import { joinLabels, relationLabel } from '#lib/prompts/labels.ts';
	import { strings } from '#lib/strings.ts';
	import type { AskCandidate } from '#lib/tellings.ts';

	// `VariableHelper` only offers a button for `child`/`sibling` (the two groups a family
	// reliably has words for -- see its own comment), and a `{spouse}` scalar chip covers
	// `spouse` on its own terms. Every other relation in `RELATIONS` fans out exactly the
	// same way if the Steward types the token by hand -- this is the one place that pattern
	// is written down, generated from the enum so a relation added there is documented here
	// for free.
	const TYPED_ONLY_RELATIONS = RELATIONS.filter(
		(relation) => relation !== 'child' && relation !== 'sibling' && relation !== 'spouse'
	);
	const variablesHelpTokens = joinLabels(
		TYPED_ONLY_RELATIONS.map((relation) => `{each ${relation}} (${relationLabel(relation)})`)
	);

	/**
	 * The Steward's control panel over one journal's pile.
	 *
	 * Online-only by design (see `#lib/api/adminPrompts.ts`): the offline outbox pushes as the
	 * signed-in person and the sync push path is journaler-only, so a Steward's write into
	 * someone else's journal has to travel by admin REST. The elder's own screens are the ones
	 * that must survive a dead connection.
	 */

	const journalId = page.params.id ?? '';

	let journal = $state<Journal | null>(null);
	let journalerName = $state('');
	let prompts = $state<Prompt[]>([]);
	let promptsTruncated = $state(false);
	// Online REST rather than the offline mirror: this whole screen is admin-scoped and online
	// (see `#lib/api/adminPrompts.ts`), and the Steward's device is a connected one.
	let context = $state<FactContext | null>(null);
	let loaded = false;
	let error = $state('');
	let announcement = $state('');
	let busy = $state('');
	let confirmingRetire = $state('');
	// Other journals the composer can also send to; empty (so the box is hidden) when the people
	// list cannot be read, because the composer still works for this one journal.
	let candidates = $state<AskCandidate[]>([]);
	let alsoAsk = $state<string[]>([]);

	// Bound to the cadence form. Reseeded from the journal only where the field still shows
	// what the server last said, so an in-flight edit is never clobbered by a reload the
	// Steward did not ask for — every write on this screen ends in `refresh()`, including
	// retiring a question or moving one up the pile (same rule as the audiences rename
	// fields).
	let cadence = $state<Journal['cadence']>('off');
	let cadenceN = $state(3);
	let timezone = $state('UTC');
	let cadenceSaved = $state(false);

	const pile = $derived(reorderable(prompts));
	const groups = $derived(groupByState(prompts));

	$effect(() => {
		if (loaded) return;
		loaded = true;
		void refresh();
	});

	function message(caught: unknown): string {
		return caught instanceof ApiError ? caught.detail : strings.errors.generic;
	}

	async function refresh(): Promise<void> {
		try {
			const [loadedJournal, people, loadedPrompts, facts] = await Promise.all([
				getJournal(journalId),
				// A people failure must not take the page down: it only costs the heading name and
				// the "also ask" list.
				listPeople().catch((): AdminPerson[] | null => null),
				listJournalPrompts(journalId),
				listJournalFacts(journalId)
			]);
			// `journal` still holds the previous fetch on this line, which is what tells an
			// in-flight cadence edit apart from an untouched field.
			cadence = reseedValue(cadence, journal?.cadence, loadedJournal.cadence);
			cadenceN = reseedValue(
				cadenceN,
				journal ? (journal.cadence_n ?? 3) : undefined,
				loadedJournal.cadence_n ?? 3
			);
			timezone = reseedValue(timezone, journal?.timezone, loadedJournal.timezone);
			journal = loadedJournal;
			journalerName = nameOf(people ?? [], loadedJournal.journaler_person_id);
			candidates = people === null ? [] : stewardAlsoAskCandidates(people, journalId);
			alsoAsk = alsoAsk.filter((id) => candidates.some((c) => c.journalId === id));
			prompts = loadedPrompts.items;
			promptsTruncated = loadedPrompts.has_more;
			context = buildContext(facts);
			error = '';
		} catch (caught) {
			error = message(caught);
		}
	}

	function nameOf(people: AdminPerson[], personId: string): string {
		return people.find((person) => person.id === personId)?.display_name ?? '';
	}

	/** Every write shares one shape: mark busy, run, reload, or surface the reason. */
	async function run(key: string, action: () => Promise<unknown>): Promise<void> {
		busy = key;
		error = '';
		try {
			await action();
			await refresh();
		} catch (caught) {
			error = message(caught);
		} finally {
			busy = '';
		}
	}

	/**
	 * The composer's two write paths. Deliberately *not* routed through `run`: `run` swallows
	 * the failure into `error`, and a resolved promise tells the composer the words were
	 * accepted — which would blank the box and lose them (CLAUDE.md: a draft is never lost).
	 * Here the reason is still surfaced, and then re-thrown so the typed question stays put.
	 */
	async function submitQuestion(key: string, action: () => Promise<unknown>): Promise<void> {
		busy = key;
		error = '';
		try {
			await action();
			await refresh();
		} catch (caught) {
			error = message(caught);
			throw caught;
		} finally {
			busy = '';
		}
	}

	/**
	 * With a box ticked the words go to the shared endpoint — also for a fan-out template, so
	 * the server's refusal copy is the single source of truth and the typed words stay put.
	 * The ticks clear only on success.
	 */
	async function sendShared(text: string): Promise<void> {
		await submitQuestion('compose', () => composeSharedQuestion([journalId, ...alsoAsk], text));
		alsoAsk = [];
	}

	function compose(text: string): Promise<void> {
		if (alsoAsk.length > 0) return sendShared(text);
		return submitQuestion('compose', () => composeJournalPrompt(journalId, text));
	}

	/** One question per member of the named collection, in one transaction. Online-only. */
	function fanout(text: string): Promise<void> {
		if (alsoAsk.length > 0) return sendShared(text);
		return submitQuestion('compose', () => composeJournalFanout(journalId, text));
	}

	function move(prompt: Prompt, direction: -1 | 1): Promise<void> {
		const writes = movePrompt(prompts, prompt.id, direction);
		if (writes.length === 0) return Promise.resolve();
		// Sequential, not `Promise.all`: SQLite has a single writer, and an ordering that half
		// applied would be harder to reason about than one that stopped where it failed.
		return run(`move:${prompt.id}:${direction}`, async () => {
			for (const write of writes) await reorderPrompt(write.id, write.position);
		});
	}

	async function retire(prompt: Prompt): Promise<void> {
		confirmingRetire = '';
		await run(`retire:${prompt.id}`, () => retirePrompt(prompt.id));
		if (error === '') announcement = strings.adminPrompts.retired;
	}

	async function saveCadence(event: SubmitEvent): Promise<void> {
		event.preventDefault();
		cadenceSaved = false;
		await run('cadence', async () => {
			const saved = await setCadence(journalId, {
				// The server stores `cadence_n` only for `every_n_days`; sending it otherwise
				// would be a value the schema has to discard anyway.
				cadence,
				cadence_n: cadence === 'every_n_days' ? cadenceN : null,
				timezone
			});
			// Adopt what the server actually stored — it discards `cadence_n` outside
			// `every_n_days` — so the form does not read as a still-unsaved edit afterwards.
			cadence = saved.cadence;
			cadenceN = saved.cadence_n ?? 3;
			timezone = saved.timezone;
		});
		cadenceSaved = error === '';
	}

	function canMoveUp(prompt: Prompt): boolean {
		return pile.length > 1 && pile[0]?.id !== prompt.id && isReorderable(prompt);
	}

	function canMoveDown(prompt: Prompt): boolean {
		return pile.length > 1 && pile[pile.length - 1]?.id !== prompt.id && isReorderable(prompt);
	}

	function isReorderable(prompt: Prompt): boolean {
		return pile.some((candidate) => candidate.id === prompt.id);
	}
</script>

<svelte:head><title>{strings.titles.adminPrompts}</title></svelte:head>

<main class="mx-auto flex max-w-3xl flex-col gap-8 p-6">
	<header class="flex flex-col gap-2">
		<h1 class="text-2xl font-semibold">
			{journalerName ? strings.adminPrompts.heading(journalerName) : strings.adminPrompts.title}
		</h1>
		<p>{strings.adminPrompts.intro}</p>
	</header>

	{#if error}
		<p data-testid="admin-prompts-error">{error}</p>
	{/if}

	<p class="sr-only" role="status" aria-live="polite" data-testid="admin-prompts-announcement">
		{announcement}
	</p>

	{#if journal === null}
		<p data-busy>{strings.admin.loading}</p>
	{:else}
		<section class="flex flex-col gap-4">
			<PromptComposer
				onsubmit={compose}
				onfanout={fanout}
				{context}
				label={strings.adminPrompts.composeLabel}
				placeholder={strings.adminPrompts.composePlaceholder}
				submitLabel={strings.adminPrompts.composeSubmit}
				testId="admin-prompt-composer"
			/>
			<AlsoAskChoice
				{candidates}
				selected={alsoAsk}
				onchange={(next) => (alsoAsk = next)}
				testId="admin-also-ask"
			/>
			<p class="text-neutral-600" data-testid="admin-prompts-variables-help">
				<strong>{strings.adminPrompts.variablesHelpTitle}:</strong>
				{strings.adminPrompts.variablesHelpBody(variablesHelpTokens)}
			</p>
		</section>

		{#if promptsTruncated}
			<p class="text-base text-neutral-600" data-testid="admin-prompts-truncated">
				{strings.admin.promptsTruncated(prompts.length)}
			</p>
		{/if}

		{#if groups.length === 0}
			<p data-testid="admin-prompts-empty">{strings.adminPrompts.emptyPile}</p>
		{/if}

		{#each groups as group (group.state)}
			<section class="flex flex-col gap-4">
				<h2 class="text-xl font-semibold">{group.heading}</h2>
				<ul class="flex flex-col gap-4">
					{#each group.prompts as prompt (prompt.id)}
						<li
							class="flex flex-col gap-3 rounded-xl border border-neutral-300 p-4"
							data-testid="admin-prompt-row"
						>
							<p class="text-lg" data-testid="admin-prompt-text">{prompt.rendered_text}</p>
							<p class="text-neutral-700" data-testid="admin-prompt-source">
								{sourceLabel(prompt)}
							</p>

							{#if isReorderable(prompt)}
								<div class="flex flex-wrap gap-3">
									<button
										class="min-h-touch flex-1 rounded-xl border border-neutral-400 disabled:opacity-40"
										onclick={() => move(prompt, -1)}
										disabled={!canMoveUp(prompt) || busy !== ''}
										data-busy={busy === `move:${prompt.id}:-1` ? '' : undefined}
										data-testid="admin-prompt-up"
									>
										{busy === `move:${prompt.id}:-1`
											? strings.busy.working
											: strings.adminPrompts.moveUp}
									</button>
									<button
										class="min-h-touch flex-1 rounded-xl border border-neutral-400 disabled:opacity-40"
										onclick={() => move(prompt, 1)}
										disabled={!canMoveDown(prompt) || busy !== ''}
										data-busy={busy === `move:${prompt.id}:1` ? '' : undefined}
										data-testid="admin-prompt-down"
									>
										{busy === `move:${prompt.id}:1`
											? strings.busy.working
											: strings.adminPrompts.moveDown}
									</button>
								</div>
							{/if}

							<!-- Two-step, inline: what retiring actually does is spelled out before the
								 second tap, rather than in a native dialog that says none of it. -->
							{#if confirmingRetire === prompt.id}
								<p data-testid="admin-prompt-retire-confirm">
									{strings.adminPrompts.retireConfirm(prompt.rendered_text)}
								</p>
								<div class="flex flex-wrap gap-3">
									<button
										class="min-h-touch flex-1 rounded-xl border border-neutral-400 disabled:opacity-60"
										onclick={() => (confirmingRetire = '')}
										disabled={busy !== ''}
										data-testid="admin-prompt-retire-cancel"
									>
										{strings.adminPrompts.keep}
									</button>
									<button
										class="min-h-touch flex-1 rounded-xl border border-red-300 bg-red-50 text-red-700 disabled:opacity-60"
										onclick={() => retire(prompt)}
										disabled={busy !== ''}
										data-testid="admin-prompt-retire-yes"
									>
										{strings.adminPrompts.retire}
									</button>
								</div>
							{:else}
								<button
									class="min-h-touch w-full rounded-xl border border-neutral-400 disabled:opacity-60"
									onclick={() => (confirmingRetire = prompt.id)}
									disabled={busy !== ''}
									data-busy={busy === `retire:${prompt.id}` ? '' : undefined}
									data-testid="admin-prompt-retire"
								>
									{busy === `retire:${prompt.id}`
										? strings.busy.removing
										: strings.adminPrompts.retire}
								</button>
							{/if}
						</li>
					{/each}
				</ul>
			</section>
		{/each}

		<form class="flex flex-col gap-3" onsubmit={saveCadence} data-testid="cadence-form">
			<!-- Native radios: unambiguous state, keyboard-operable for free (same call as the
				 default-audience picker on the groups screen). -->
			<fieldset class="flex flex-col gap-2">
				<legend class="text-xl font-semibold">{strings.adminPrompts.cadenceHeading}</legend>
				{#each [['off', strings.adminPrompts.cadenceOff], ['daily', strings.adminPrompts.cadenceDaily], ['every_n_days', strings.adminPrompts.cadenceEveryNDays], ['weekly', strings.adminPrompts.cadenceWeekly]] as const as [value, label] (value)}
					<label class="flex min-h-touch items-center gap-3">
						<input
							type="radio"
							class="h-6 w-6"
							name="cadence"
							{value}
							checked={cadence === value}
							onchange={() => (cadence = value)}
							data-testid={`cadence-${value}`}
						/>
						<span>{label}</span>
					</label>
				{/each}
			</fieldset>

			{#if cadence === 'every_n_days'}
				<label class="flex flex-col gap-2">
					<span>{strings.adminPrompts.cadenceNLabel}</span>
					<input
						class="min-h-touch rounded-xl border border-neutral-400 px-4 text-lg"
						type="number"
						min="1"
						bind:value={cadenceN}
						data-testid="cadence-n"
					/>
				</label>
			{/if}

			<label class="flex flex-col gap-2">
				<span>{strings.adminPrompts.cadenceTimezoneLabel}</span>
				<input
					class="min-h-touch rounded-xl border border-neutral-400 px-4 text-lg"
					type="text"
					bind:value={timezone}
					data-testid="cadence-timezone"
				/>
			</label>

			<button
				class="min-h-touch-lg w-full rounded-xl border border-neutral-400 disabled:opacity-60"
				type="submit"
				disabled={busy === 'cadence'}
				data-busy={busy === 'cadence' ? '' : undefined}
				data-testid="cadence-save"
			>
				{busy === 'cadence' ? strings.adminPrompts.cadenceSaving : strings.adminPrompts.cadenceSave}
			</button>
			{#if cadenceSaved}
				<p data-testid="cadence-saved">{strings.adminPrompts.cadenceSaved}</p>
			{/if}
		</form>
	{/if}
</main>
