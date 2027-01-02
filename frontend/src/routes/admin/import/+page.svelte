<script lang="ts">
	import { ApiError } from '#lib/api/client.ts';
	import { downloadArchive, entryExportUrl } from '#lib/api/export.ts';
	import {
		applyImport,
		previewImport,
		type ImportDecision,
		type ImportPlan,
		type ImportResult,
		type PersonAction
	} from '#lib/api/imports.ts';
	import {
		decisionProblem,
		defaultDecisions,
		isNoOp,
		localPeopleOptions,
		matchLabel,
		planSummary
	} from '#lib/admin/importPlan.ts';
	import ImportRecordList from '#lib/components/ImportRecordList.svelte';
	import { strings } from '#lib/strings.ts';

	/**
	 * The Steward's import screen. Three stages, no modals: choose a file, review what it would
	 * do, then confirm. The archive is uploaded twice (once here for preview, once on Import) —
	 * `/apply` always re-reads and re-plans the bytes itself rather than trusting this screen's
	 * plan, so nothing here needs to round-trip back to the server beyond the decisions below.
	 */

	let file = $state<File | null>(null);
	let plan = $state<ImportPlan | null>(null);
	let decisions = $state<ImportDecision[]>([]);
	let result = $state<ImportResult | null>(null);
	let loadingPreview = $state(false);
	let applying = $state(false);
	/** The conflict copy being downloaded; '' while none is. */
	let downloading = $state('');
	let error = $state('');

	function message(caught: unknown): string {
		return caught instanceof ApiError ? caught.detail : strings.errors.generic;
	}

	const localOptions = $derived(plan ? localPeopleOptions(plan.people) : []);
	const problem = $derived(plan ? decisionProblem(plan.people, decisions) : null);
	const noOp = $derived(plan !== null && isNoOp(plan));

	async function chooseFile(event: Event): Promise<void> {
		const input = event.currentTarget as HTMLInputElement;
		const chosen = input.files?.[0] ?? null;

		file = chosen;
		plan = null;
		decisions = [];
		result = null;
		error = '';
		if (chosen === null) return;

		loadingPreview = true;
		try {
			const loaded = await previewImport(chosen);
			plan = loaded;
			decisions = defaultDecisions(loaded.people);
		} catch (caught) {
			error = message(caught);
		} finally {
			loadingPreview = false;
		}
	}

	/**
	 * Switching action never touches `restore_grant` — the backend honours it for a `create`
	 * decision too (`resolve_id_map` collects it before branching on action), so a Steward who
	 * ticks restore, tries a different action, then comes back to `map` should not find it
	 * silently cleared. `local_person_id` is left blank rather than guessed at: auto-filling
	 * the first option could silently pick the wrong person (even the journaler themselves),
	 * and `decisionProblem` already blocks a `map` with no target, which is a safer failure
	 * mode than a wrong one.
	 */
	function setAction(archivePersonId: string, action: PersonAction): void {
		decisions = decisions.map((decision) =>
			decision.archive_person_id === archivePersonId
				? {
						...decision,
						action,
						local_person_id: action === 'map' ? decision.local_person_id : null
					}
				: decision
		);
	}

	function setLocalPerson(archivePersonId: string, localPersonId: string): void {
		decisions = decisions.map((decision) =>
			decision.archive_person_id === archivePersonId
				? { ...decision, local_person_id: localPersonId }
				: decision
		);
	}

	function setRestoreGrant(archivePersonId: string, restore: boolean): void {
		decisions = decisions.map((decision) =>
			decision.archive_person_id === archivePersonId
				? { ...decision, restore_grant: restore }
				: decision
		);
	}

	function decisionFor(archivePersonId: string): ImportDecision | undefined {
		return decisions.find((decision) => decision.archive_person_id === archivePersonId);
	}

	async function apply(): Promise<void> {
		if (file === null || plan === null || problem !== null || noOp || applying) return;
		applying = true;
		error = '';
		try {
			result = await applyImport(file, decisions);
		} catch (caught) {
			error = message(caught);
		} finally {
			applying = false;
		}
	}

	async function saveConflictCopy(entryId: string): Promise<void> {
		if (downloading !== '') return;
		downloading = entryId;
		try {
			await downloadArchive(entryExportUrl(entryId), 'memory.zip');
		} catch {
			// The rest of the result stays on screen either way; a failed single download here
			// is not worth losing the Steward's place over.
		} finally {
			downloading = '';
		}
	}

	function collectionLabel(collection: string): string {
		return collection.replace(/_/g, ' ');
	}
</script>

<svelte:head><title>{strings.titles.adminImport}</title></svelte:head>

<main class="mx-auto flex max-w-3xl flex-col gap-8 p-6" data-testid="admin-import">
	<h1 class="text-2xl font-semibold">{strings.importArchive.title}</h1>
	<p class="text-neutral-700">{strings.importArchive.intro}</p>

	{#if error}
		<p data-testid="import-error">{error}</p>
	{/if}

	<label class="flex flex-col gap-2">
		<span class="text-lg">{strings.importArchive.chooseFile}</span>
		<span class="text-neutral-600">{strings.importArchive.chooseFileHint}</span>
		<input
			class="min-h-touch-lg rounded-xl border border-neutral-400 px-4 text-lg"
			type="file"
			accept=".zip,application/zip"
			onchange={chooseFile}
			data-testid="import-file"
		/>
	</label>

	{#if loadingPreview}
		<p data-testid="import-preview-working" data-busy>{strings.importArchive.previewWorking}</p>
	{/if}

	{#if plan}
		<section class="flex flex-col gap-3">
			<h2 class="text-xl font-semibold">{strings.importArchive.countsHeading}</h2>
			<p data-testid="import-summary">{planSummary(plan)}</p>
			<table class="w-full text-left" data-testid="import-counts">
				<thead>
					<tr class="text-neutral-600">
						<th class="py-1 font-normal">collection</th>
						<th class="py-1 font-normal">new</th>
						<th class="py-1 font-normal">updated</th>
						<th class="py-1 font-normal">identical</th>
						<th class="py-1 font-normal">conflict</th>
					</tr>
				</thead>
				<tbody>
					{#each Object.entries(plan.by_collection) as [collection, counts] (collection)}
						<tr class="border-t border-neutral-200">
							<td class="py-1">{collectionLabel(collection)}</td>
							<td class="py-1">{counts.new}</td>
							<td class="py-1">{counts.updated}</td>
							<td class="py-1">{counts.identical}</td>
							<td class="py-1">{counts.conflict}</td>
						</tr>
					{/each}
				</tbody>
			</table>
		</section>

		{#if plan.replacements.length > 0}
			<ImportRecordList
				heading={strings.importArchive.replacementsHeading}
				intro={strings.importArchive.replacementsIntro}
				rows={plan.replacements}
				testid="import-replacements"
				rowTestid="import-replacement-row"
				labelFor={collectionLabel}
			/>
		{/if}

		{#if plan.conflicts.length > 0}
			<ImportRecordList
				heading={strings.importArchive.conflictsHeading}
				intro={strings.importArchive.conflictsIntro}
				rows={plan.conflicts}
				testid="import-conflicts"
				rowTestid="import-conflict-row"
				labelFor={collectionLabel}
			/>
		{/if}

		<section class="flex flex-col gap-4">
			<h2 class="text-xl font-semibold">{strings.importArchive.peopleHeading}</h2>
			<p class="text-neutral-700">{strings.importArchive.peopleIntro}</p>
			<ul class="flex flex-col gap-4" data-testid="import-people">
				{#each plan.people as person (person.archive_person_id)}
					{const decision = $derived(decisionFor(person.archive_person_id))}
					<li
						class="flex flex-col gap-3 rounded-xl border border-neutral-300 p-4"
						data-testid="import-person-row"
					>
						<div>
							<span class="text-lg font-semibold">{person.display_name}</span>
							<span class="block text-neutral-700">{matchLabel(person)}</span>
						</div>

						<label class="flex flex-col gap-2">
							<span>{strings.importArchive.personActionLabel}</span>
							<select
								class="min-h-touch rounded-xl border border-neutral-400 px-4 text-lg"
								value={decision?.action}
								onchange={(event) =>
									setAction(person.archive_person_id, event.currentTarget.value as PersonAction)}
								data-testid="import-person-action"
							>
								<option value="map">{strings.importArchive.actionMap}</option>
								<option value="create">{strings.importArchive.actionCreate}</option>
								{#if !person.is_journaler}
									<option value="skip">{strings.importArchive.actionSkip}</option>
								{/if}
							</select>
						</label>

						{#if decision?.action === 'map'}
							<label class="flex flex-col gap-2">
								<span>{strings.importArchive.localPersonLabel}</span>
								<select
									class="min-h-touch rounded-xl border border-neutral-400 px-4 text-lg"
									value={decision.local_person_id ?? ''}
									onchange={(event) =>
										setLocalPerson(person.archive_person_id, event.currentTarget.value)}
									data-testid="import-person-local"
								>
									<option value="" disabled>{strings.importArchive.localPersonPlaceholder}</option>
									{#each localOptions as option (option.id)}
										<option value={option.id}>{option.label}</option>
									{/each}
								</select>
							</label>

							{#if person.has_grant_in_archive}
								<label class="flex min-h-touch items-center gap-3">
									<input
										type="checkbox"
										checked={decision.restore_grant}
										onchange={(event) =>
											setRestoreGrant(person.archive_person_id, event.currentTarget.checked)}
										data-testid="import-person-restore-grant"
									/>
									<span>{strings.importArchive.restoreGrantLabel}</span>
								</label>
								{#if person.new_audiences.length > 0}
									<div class="text-neutral-700" data-testid="import-person-new-audiences">
										<p>{strings.importArchive.newAudiencesLine(person.new_audiences)}</p>
										<p>{strings.importArchive.newAudiencesWarning}</p>
									</div>
								{/if}
							{/if}
						{/if}
					</li>
				{/each}
			</ul>
		</section>

		{#if problem}
			<p data-testid="import-problem">{problem}</p>
		{/if}

		<button
			type="button"
			class="min-h-touch-lg w-full rounded-2xl bg-neutral-900 text-xl font-semibold text-white disabled:opacity-60"
			onclick={apply}
			disabled={problem !== null || noOp || applying}
			data-busy={applying ? '' : undefined}
			data-testid="import-submit"
		>
			{noOp
				? strings.importArchive.nothingToDo
				: applying
					? strings.importArchive.submitWorking
					: strings.importArchive.submit}
		</button>
	{/if}

	{#if result}
		<section
			class="flex flex-col gap-3 rounded-xl border border-neutral-300 p-4"
			data-testid="import-result"
		>
			<h2 class="text-xl font-semibold">{strings.importArchive.resultHeading}</h2>
			<p>
				{strings.importArchive.summaryNew(result.totals.new)}, {strings.importArchive.summaryUpdated(
					result.totals.updated
				)}, {strings.importArchive.summaryAlreadyHere(result.totals.identical)}.
			</p>
			{#if result.imported_blob_count > 0}
				<p>{strings.importArchive.resultBlobCount(result.imported_blob_count)}</p>
			{/if}
			{#if result.conflict_copy_ids.length > 0}
				<p>{strings.importArchive.resultConflictCopies(result.conflict_copy_ids.length)}</p>
				<ul class="flex flex-col gap-2">
					{#each result.conflict_copy_ids as entryId (entryId)}
						<li>
							<button
								type="button"
								class="min-h-touch rounded-xl border border-neutral-400 px-4 disabled:opacity-60"
								onclick={() => saveConflictCopy(entryId)}
								disabled={downloading !== ''}
								data-busy={downloading === entryId ? '' : undefined}
								data-testid="import-result-conflict-link"
							>
								{downloading === entryId
									? strings.exportArchive.working
									: strings.importArchive.resultLink}
							</button>
						</li>
					{/each}
				</ul>
			{/if}
			{#if result.preserved_copy_ids.length > 0}
				<p>{strings.importArchive.resultPreservedCopies(result.preserved_copy_ids.length)}</p>
			{/if}
			{#if result.withheld_memberships > 0}
				<p>{strings.importArchive.resultWithheldMemberships(result.withheld_memberships)}</p>
			{/if}
		</section>
	{/if}
</main>
