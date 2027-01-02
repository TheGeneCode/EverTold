<script lang="ts">
	import { ApiError } from '#lib/api/client.ts';
	import {
		createAudience,
		deleteAudience,
		listAudiences,
		listPeople,
		setDefaultAudience,
		updateAudience,
		type AdminAudience,
		type AdminPerson
	} from '#lib/api/admin.ts';
	import { eligibleMembers, memberSummary, missingDefaultWarning } from '#lib/admin/audiences.ts';
	import { reseedRecord } from '#lib/admin/reseed.ts';
	import { strings } from '#lib/strings.ts';

	interface JournalGroups {
		journalId: string;
		journalerName: string;
		audiences: AdminAudience[];
	}

	let people = $state<AdminPerson[]>([]);
	let journals = $state<JournalGroups[]>([]);
	let names = $state<Record<string, string>>({});
	let newNames = $state<Record<string, string>>({});
	let savedId = $state('');
	let savedTimer: ReturnType<typeof setTimeout>;
	let busy = $state('');
	let error = $state('');
	let confirmingDelete = $state('');
	let loaded = false;

	$effect(() => {
		if (loaded) return;
		loaded = true;
		void refresh();
	});

	async function refresh() {
		try {
			// Captured before `journals` is overwritten: these are the names the rename fields
			// were last seeded from, and `reseedRecord` needs them to tell an in-flight edit
			// apart from an untouched field. Every action on this screen ends in `refresh()`,
			// so seeding unconditionally would let a membership toggle in one group erase a
			// rename the Steward hasn't saved yet in another.
			const previousAudiences = journals.flatMap((journal) => journal.audiences);
			people = await listPeople();
			const journalers = people.filter(
				(person) => person.role === 'journaler' && person.journal_id
			);
			journals = await Promise.all(
				journalers.map(async (journaler) => ({
					journalId: journaler.journal_id as string,
					journalerName: journaler.display_name,
					audiences: await listAudiences(journaler.journal_id as string)
				}))
			);
			names = reseedRecord(
				names,
				previousAudiences,
				journals.flatMap((journal) => journal.audiences),
				(audience) => audience.id,
				(audience) => audience.name
			);
		} catch (caught) {
			error = message(caught);
		}
	}

	function message(caught: unknown): string {
		return caught instanceof ApiError ? caught.detail : strings.errors.generic;
	}

	/** Every save shares one shape: mark busy, run, confirm warmly, or surface the reason. */
	async function save(key: string, run: () => Promise<unknown>) {
		busy = key;
		error = '';
		try {
			await run();
			await refresh();
			savedId = key;
			// Clears itself: a confirmation that never leaves stops reading as confirmation.
			clearTimeout(savedTimer);
			savedTimer = setTimeout(() => {
				if (savedId === key) savedId = '';
			}, 3000);
		} catch (caught) {
			// Leave the control in its pre-save state so nothing is silently lost.
			error = message(caught);
		} finally {
			busy = '';
		}
	}

	function rename(audience: AdminAudience) {
		return save(audience.id, async () => {
			const saved = await updateAudience(audience.id, {
				name: names[audience.id] ?? audience.name
			});
			// Adopt what the server actually stored, so a name it normalises does not leave the
			// field looking like a still-unsaved edit to every later refresh.
			names = { ...names, [audience.id]: saved.name };
		});
	}

	function toggleMember(audience: AdminAudience, personId: string, checked: boolean) {
		const member_ids = checked
			? [...audience.member_ids, personId]
			: audience.member_ids.filter((id) => id !== personId);
		// Membership saves on toggle: that is autosave, and it is safe because it is a single
		// reversible tap.
		return save(`${audience.id}:${personId}`, () => updateAudience(audience.id, { member_ids }));
	}

	function addGroup(journal: JournalGroups) {
		const name = (newNames[journal.journalId] ?? '').trim();
		if (name === '') return;
		return save(`new:${journal.journalId}`, async () => {
			await createAudience(journal.journalId, name);
			newNames = { ...newNames, [journal.journalId]: '' };
		});
	}

	function chooseDefault(journalId: string, audienceId: string | null) {
		return save(`default:${journalId}`, () => setDefaultAudience(journalId, audienceId));
	}

	function remove(audience: AdminAudience) {
		// Deliberately does NOT clear `confirmingDelete` up front, unlike the arm step above:
		// clearing it here unconditionally used to hide the confirm block (and its "Deleting…"
		// label) the instant the button was tapped, before the request even resolved — so the
		// busy label never rendered, and a failed delete lost the confirm state `save()`'s own
		// catch comment promises to preserve. Leaving it set keeps the confirm block (and its
		// busy label) visible while the request is in flight, and on failure, so the Steward can
		// just retry. On success `refresh()` drops the audience from the list, which makes this
		// stale id moot without needing to clear it here.
		return save(`delete:${audience.id}`, () => deleteAudience(audience.id));
	}
</script>

<svelte:head><title>{strings.titles.groups}</title></svelte:head>

<main class="mx-auto flex max-w-3xl flex-col gap-8 p-6" data-testid="admin-audiences">
	<h1 class="text-2xl font-semibold">{strings.audiences.title}</h1>
	<p>{strings.audiences.intro}</p>

	{#if error}
		<p data-testid="audience-error">{error}</p>
	{/if}

	{#if journals.length === 0}
		<p>{strings.audiences.noJournals}</p>
	{/if}

	{#each journals as journal (journal.journalId)}
		{const eligible = $derived(eligibleMembers(people, journal.journalId))}
		{const warning = $derived(missingDefaultWarning(journal.audiences))}
		<section class="flex flex-col gap-6">
			<h2 class="text-xl font-semibold">
				{strings.audiences.journalHeading(journal.journalerName)}
			</h2>

			{#if warning}
				<!-- A warning, not an error: no alarm styling. -->
				<p data-testid="audience-default-warning">{warning}</p>
			{/if}

			{#each journal.audiences as audience (audience.id)}
				<article
					class="flex flex-col gap-4 rounded-xl border border-neutral-300 p-4"
					data-testid="audience-group"
				>
					<label class="flex flex-col gap-2">
						<span>{strings.audiences.renameLabel}</span>
						<input
							class="min-h-touch rounded-xl border border-neutral-400 px-4 text-lg"
							type="text"
							bind:value={names[audience.id]}
							data-testid="audience-name"
						/>
					</label>
					<!-- An explicit save, not autosave on blur: a stray tap mid-rename on a phone
						 should not commit a half-typed name. -->
					<button
						class="min-h-touch w-full rounded-xl border border-neutral-400 disabled:opacity-60"
						onclick={() => rename(audience)}
						disabled={busy === audience.id}
						data-busy={busy === audience.id ? '' : undefined}
						data-testid="audience-save"
					>
						{busy === audience.id ? strings.audiences.saving : strings.audiences.save}
					</button>
					{#if savedId === audience.id}
						<p>{strings.audiences.saved}</p>
					{/if}

					<p class="text-neutral-700">{memberSummary(audience, people)}</p>

					<fieldset class="flex flex-col gap-2">
						<legend>{strings.audiences.membersHeading}</legend>
						{#if eligible.length === 0}
							<p>{strings.audiences.noEligible}</p>
						{:else}
							{#each eligible as person (person.id)}
								<label class="flex min-h-touch items-center gap-3">
									<input
										type="checkbox"
										class="h-6 w-6"
										checked={audience.member_ids.includes(person.id)}
										onchange={(event) =>
											toggleMember(audience, person.id, event.currentTarget.checked)}
										data-testid="audience-member"
									/>
									<span>{person.display_name}</span>
								</label>
							{/each}
						{/if}
					</fieldset>

					<button
						class="min-h-touch w-full rounded-xl border border-neutral-400 disabled:opacity-60"
						onclick={() => (confirmingDelete = audience.id)}
						disabled={busy !== ''}
						data-testid="audience-delete"
					>
						{strings.audiences.delete}
					</button>
					<!-- Two-step and inline, same shape as the life-facts remove: this one can't be
						 undone, so the second tap is what carries the affected-story count. -->
					{#if confirmingDelete === audience.id}
						<p data-testid="audience-delete-confirm">
							{strings.audiences.deleteConfirm(audience.name, audience.shared_entry_count)}
						</p>
						<button
							class="min-h-touch w-full rounded-xl border border-neutral-400 disabled:opacity-60"
							onclick={() => remove(audience)}
							disabled={busy !== ''}
							data-busy={busy === `delete:${audience.id}` ? '' : undefined}
							data-testid="audience-delete-yes"
						>
							{busy === `delete:${audience.id}`
								? strings.audiences.deleting
								: strings.audiences.delete}
						</button>
					{/if}
				</article>
			{/each}

			<form
				class="flex flex-col gap-3"
				onsubmit={(event) => {
					event.preventDefault();
					void addGroup(journal);
				}}
			>
				<label class="flex flex-col gap-2">
					<span>{strings.audiences.newGroupLabel}</span>
					<input
						class="min-h-touch rounded-xl border border-neutral-400 px-4 text-lg"
						type="text"
						bind:value={newNames[journal.journalId]}
						data-testid="audience-create-name"
						required
					/>
				</label>
				<button
					class="min-h-touch-lg w-full rounded-xl bg-neutral-800 text-lg text-white disabled:opacity-60"
					type="submit"
					disabled={busy === `new:${journal.journalId}`}
					data-busy={busy === `new:${journal.journalId}` ? '' : undefined}
					data-testid="audience-create-submit"
				>
					{busy === `new:${journal.journalId}`
						? strings.busy.creating
						: strings.audiences.newGroupCreate}
				</button>
			</form>

			<!-- Native radios: unambiguous state and keyboard-operable for free. -->
			<fieldset class="flex flex-col gap-2">
				<legend class="text-lg font-semibold">{strings.audiences.defaultHeading}</legend>
				<p>{strings.audiences.defaultExplain}</p>
				{#each journal.audiences as audience (audience.id)}
					<label class="flex min-h-touch items-center gap-3">
						<input
							type="radio"
							class="h-6 w-6"
							name={`default-${journal.journalId}`}
							checked={audience.is_default}
							onchange={() => chooseDefault(journal.journalId, audience.id)}
							data-testid="audience-default"
						/>
						<span>{audience.name}</span>
					</label>
				{/each}
				<label class="flex min-h-touch items-center gap-3">
					<input
						type="radio"
						class="h-6 w-6"
						name={`default-${journal.journalId}`}
						checked={journal.audiences.every((audience) => !audience.is_default)}
						onchange={() => chooseDefault(journal.journalId, null)}
						data-testid="audience-default"
					/>
					<span>{strings.audiences.defaultNone}</span>
				</label>
			</fieldset>
		</section>
	{/each}
</main>
