<script lang="ts">
	import { page } from '$app/state';
	import { listPeople, type AdminPerson } from '#lib/api/admin.ts';
	import { getJournal } from '#lib/api/adminPrompts.ts';
	import { ApiError } from '#lib/api/client.ts';
	import {
		confirmFact,
		listJournalFacts,
		patchJournalFact,
		saveJournalFact,
		trashFact,
		type LifeFact
	} from '#lib/api/facts.ts';
	import type { Journal } from '#lib/api/journals.ts';
	import { describeFact, FACT_GROUPS, groupFacts, suggestions } from '#lib/admin/facts.ts';
	import { strings } from '#lib/strings.ts';

	/**
	 * The Steward's panel over one journal's life facts, and the only place a Viewer's
	 * suggestion can be acted on until the MVP's viewer screens land.
	 *
	 * Online-only by design, exactly like the prompts panel next door: the offline outbox pushes
	 * as the signed-in person and the sync push path is journaler-only, so a Steward's write into
	 * someone else's journal has to travel by admin REST. The elder's own `/about` screen is the
	 * one that must survive a dead connection.
	 */

	const journalId = page.params.id ?? '';

	let journal = $state<Journal | null>(null);
	let journalerName = $state('');
	let people = $state<AdminPerson[]>([]);
	let facts = $state<LifeFact[]>([]);
	let loaded = false;
	let error = $state('');
	let announcement = $state('');
	let busy = $state('');

	// The "Add a detail" form. Seeded to the first group so the picker always has an answer.
	let addKey = $state(FACT_GROUPS[0]!.key);
	let addName = $state('');
	// `null`, not `''`: `bind:value` on a numeric input hands back a number or null, never the
	// string that was typed — so an unknown year is null all the way to the wire.
	let addYear = $state<number | null>(null);

	// Inline edit of one row at a time — a table of live inputs would be a table of ways to
	// change the wrong person's name.
	let editingId = $state('');
	let editName = $state('');
	let editYear = $state<number | null>(null);
	let confirmingRemove = $state('');

	const inbox = $derived(suggestions(facts));
	const groups = $derived(groupFacts(facts));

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
			const [loadedJournal, loadedPeople, loadedFacts] = await Promise.all([
				getJournal(journalId),
				listPeople(),
				listJournalFacts(journalId)
			]);
			journal = loadedJournal;
			people = loadedPeople;
			journalerName =
				loadedPeople.find((person) => person.id === loadedJournal.journaler_person_id)
					?.display_name ?? '';
			facts = loadedFacts;
			error = '';
		} catch (caught) {
			error = message(caught);
		}
	}

	/** Every write shares one shape: mark busy, run, reload, or surface the reason. */
	async function run(key: string, action: () => Promise<unknown>): Promise<boolean> {
		busy = key;
		error = '';
		try {
			await action();
			await refresh();
			return error === '';
		} catch (caught) {
			error = message(caught);
			return false;
		} finally {
			busy = '';
		}
	}

	function suggesterName(fact: LifeFact): string {
		if (fact.suggested_by_person_id === null) return strings.facts.suggestedByUnknown;
		const person = people.find((candidate) => candidate.id === fact.suggested_by_person_id);
		return person === undefined
			? strings.facts.suggestedByUnknown
			: strings.facts.suggestedBy(person.display_name);
	}

	async function add(event: SubmitEvent): Promise<void> {
		event.preventDefault();
		const group = FACT_GROUPS.find((candidate) => candidate.key === addKey);
		if (group === undefined || addName.trim() === '') return;
		const ok = await run('add', () =>
			saveJournalFact(journalId, {
				kind: group.kind,
				name: addName.trim(),
				role: group.role,
				relation: group.relation,
				birth_year: addYear
			})
		);
		// Cleared only once the server has it — a failed add keeps the typed name on screen,
		// the same rule the composer follows.
		if (ok) {
			addName = '';
			addYear = null;
		}
	}

	function startEdit(fact: LifeFact): void {
		confirmingRemove = '';
		editingId = fact.id;
		editName = fact.name;
		editYear = fact.birth_year;
	}

	async function saveEdit(event: SubmitEvent): Promise<void> {
		event.preventDefault();
		const id = editingId;
		if (id === '' || editName.trim() === '') return;
		// PATCH, not POST: a POST carrying a relation mints a second sibling instead of
		// renaming the one that is there. Only a singleton role upserts.
		const ok = await run(`edit:${id}`, () =>
			patchJournalFact(id, { name: editName.trim(), birth_year: editYear })
		);
		if (ok) editingId = '';
	}

	async function remove(fact: LifeFact): Promise<void> {
		confirmingRemove = '';
		const ok = await run(`remove:${fact.id}`, () => trashFact(fact.id));
		if (ok) announcement = strings.facts.removed;
	}

	async function accept(fact: LifeFact): Promise<void> {
		const ok = await run(`confirm:${fact.id}`, () => confirmFact(fact.id));
		if (ok) announcement = strings.facts.confirmed;
	}

	async function decline(fact: LifeFact): Promise<void> {
		// Soft delete, never a hard one: a declined suggestion sits in the same 30-day trash as
		// everything else, because somebody's guess about a family member is still a memory.
		const ok = await run(`decline:${fact.id}`, () => trashFact(fact.id));
		if (ok) announcement = strings.facts.declined;
	}
</script>

<svelte:head><title>{strings.titles.adminFacts}</title></svelte:head>

<main class="mx-auto flex max-w-3xl flex-col gap-8 p-6">
	<header class="flex flex-col gap-2">
		<h1 class="text-2xl font-semibold">
			{journalerName ? strings.facts.adminHeading(journalerName) : strings.facts.adminTitle}
		</h1>
		<p>{strings.facts.adminIntro}</p>
	</header>

	{#if error}
		<p data-testid="admin-facts-error">{error}</p>
	{/if}

	<p class="sr-only" role="status" aria-live="polite" data-testid="admin-facts-announcement">
		{announcement}
	</p>

	{#if journal === null}
		<p data-busy>{strings.admin.loading}</p>
	{:else}
		<!-- The inbox comes first: it is the only thing on this screen that somebody outside the
			 family's admin is waiting on. -->
		<section class="flex flex-col gap-4">
			<h2 class="text-xl font-semibold">{strings.facts.suggestionsHeading}</h2>
			<p>{strings.facts.suggestionsIntro}</p>

			{#if inbox.length === 0}
				<p data-testid="admin-facts-suggestions-empty">{strings.facts.suggestionsEmpty}</p>
			{:else}
				<ul class="flex flex-col gap-4" data-testid="admin-facts-suggestions">
					{#each inbox as fact (fact.id)}
						<li
							class="flex flex-col gap-3 rounded-xl border border-neutral-300 p-4"
							data-testid="admin-facts-suggestion"
						>
							<p class="text-lg" data-testid="admin-facts-suggestion-text">
								{describeFact(fact)}
							</p>
							<p class="text-neutral-700">{suggesterName(fact)}</p>
							<p class="text-neutral-700">{strings.facts.declineExplain}</p>
							<div class="flex flex-wrap gap-3">
								<button
									class="min-h-touch flex-1 rounded-xl border border-neutral-400 disabled:opacity-60"
									onclick={() => accept(fact)}
									disabled={busy !== ''}
									data-busy={busy === `confirm:${fact.id}` ? '' : undefined}
									data-testid="admin-facts-confirm"
								>
									{busy === `confirm:${fact.id}` ? strings.busy.saving : strings.facts.confirm}
								</button>
								<button
									class="min-h-touch flex-1 rounded-xl border border-neutral-400 disabled:opacity-60"
									onclick={() => decline(fact)}
									disabled={busy !== ''}
									data-busy={busy === `decline:${fact.id}` ? '' : undefined}
									data-testid="admin-facts-decline"
								>
									{busy === `decline:${fact.id}` ? strings.busy.removing : strings.facts.decline}
								</button>
							</div>
						</li>
					{/each}
				</ul>
			{/if}
		</section>

		<section class="flex flex-col gap-4">
			<h2 class="text-xl font-semibold">{strings.facts.detailsHeading}</h2>

			{#if groups.length === 0}
				<p data-testid="admin-facts-empty">{strings.facts.detailsEmpty}</p>
			{/if}

			{#each groups as group (group.key)}
				<section class="flex flex-col gap-3" data-testid="admin-facts-group">
					<h3 class="text-lg font-semibold" data-testid="admin-facts-group-heading">
						{group.heading}
					</h3>
					<ul class="flex flex-col gap-3">
						{#each group.facts as fact (fact.id)}
							<li
								class="flex flex-col gap-3 rounded-xl border border-neutral-300 p-4"
								data-testid="admin-fact-row"
							>
								{#if editingId === fact.id}
									<form class="flex flex-col gap-3" onsubmit={saveEdit}>
										<label class="flex flex-col gap-2">
											<span>{strings.facts.nameColumn}</span>
											<input
												class="min-h-touch rounded-xl border border-neutral-400 px-4 text-lg"
												type="text"
												bind:value={editName}
												data-testid="admin-fact-edit-name"
											/>
										</label>
										<label class="flex flex-col gap-2">
											<span>{strings.facts.addYearLabel}</span>
											<input
												class="min-h-touch rounded-xl border border-neutral-400 px-4 text-lg"
												type="number"
												inputmode="numeric"
												min="1800"
												max="3000"
												step="1"
												bind:value={editYear}
												data-testid="admin-fact-edit-year"
											/>
										</label>
										<div class="flex flex-wrap gap-3">
											<button
												class="min-h-touch flex-1 rounded-xl border border-neutral-400 disabled:opacity-60"
												type="submit"
												disabled={busy !== ''}
												data-busy={busy === `edit:${fact.id}` ? '' : undefined}
												data-testid="admin-fact-edit-save"
											>
												{busy === `edit:${fact.id}` ? strings.busy.saving : strings.facts.editSave}
											</button>
											<button
												class="min-h-touch flex-1 rounded-xl border border-neutral-400"
												type="button"
												onclick={() => (editingId = '')}
												data-testid="admin-fact-edit-cancel"
											>
												{strings.facts.editCancel}
											</button>
										</div>
									</form>
								{:else}
									<p class="text-lg" data-testid="admin-fact-name">{fact.name}</p>
									<p class="text-neutral-700" data-testid="admin-fact-year">
										{strings.facts.birthYearColumn}: {fact.birth_year ?? strings.facts.unknownYear}
									</p>
									<div class="flex flex-wrap gap-3">
										<button
											class="min-h-touch flex-1 rounded-xl border border-neutral-400 disabled:opacity-60"
											onclick={() => startEdit(fact)}
											disabled={busy !== ''}
											data-testid="admin-fact-edit"
										>
											{strings.facts.edit}
										</button>
										<button
											class="min-h-touch flex-1 rounded-xl border border-neutral-400 disabled:opacity-60"
											onclick={() => (confirmingRemove = fact.id)}
											disabled={busy !== ''}
											data-testid="admin-fact-remove"
										>
											{strings.facts.remove}
										</button>
									</div>
								{/if}

								<!-- Two-step and inline: this writes into somebody else's journal, so what
									 removing actually does is spelled out before the second tap. -->
								{#if confirmingRemove === fact.id}
									<p data-testid="admin-fact-remove-confirm">
										{strings.facts.removeConfirm(fact.name)}
									</p>
									<button
										class="min-h-touch w-full rounded-xl border border-neutral-400 disabled:opacity-60"
										onclick={() => remove(fact)}
										disabled={busy !== ''}
										data-busy={busy === `remove:${fact.id}` ? '' : undefined}
										data-testid="admin-fact-remove-yes"
									>
										{busy === `remove:${fact.id}` ? strings.busy.removing : strings.facts.remove}
									</button>
								{/if}
							</li>
						{/each}
					</ul>
				</section>
			{/each}
		</section>

		<form class="flex flex-col gap-3" onsubmit={add} data-testid="admin-facts-add">
			<h2 class="text-xl font-semibold">{strings.facts.addHeading}</h2>
			<label class="flex flex-col gap-2">
				<span>{strings.facts.addGroupLabel}</span>
				<select
					class="min-h-touch rounded-xl border border-neutral-400 px-4 text-lg"
					bind:value={addKey}
					data-testid="admin-facts-add-group"
				>
					{#each FACT_GROUPS as group (group.key)}
						<option value={group.key}>{group.heading}</option>
					{/each}
				</select>
			</label>
			<label class="flex flex-col gap-2">
				<span>{strings.facts.addNameLabel}</span>
				<input
					class="min-h-touch rounded-xl border border-neutral-400 px-4 text-lg"
					type="text"
					bind:value={addName}
					data-testid="admin-facts-add-name"
				/>
			</label>
			<label class="flex flex-col gap-2">
				<span>{strings.facts.addYearLabel}</span>
				<input
					class="min-h-touch rounded-xl border border-neutral-400 px-4 text-lg"
					type="number"
					inputmode="numeric"
					min="1800"
					max="3000"
					step="1"
					bind:value={addYear}
					data-testid="admin-facts-add-year"
				/>
			</label>
			<button
				class="min-h-touch-lg w-full rounded-xl border border-neutral-400 disabled:opacity-60"
				type="submit"
				disabled={busy === 'add' || addName.trim() === ''}
				data-busy={busy === 'add' ? '' : undefined}
				data-testid="admin-facts-add-submit"
			>
				{busy === 'add' ? strings.busy.saving : strings.facts.addSubmit}
			</button>
		</form>
	{/if}
</main>
