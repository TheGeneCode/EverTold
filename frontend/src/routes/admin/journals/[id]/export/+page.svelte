<script lang="ts">
	import { page } from '$app/state';
	import { resolve } from '$app/paths';
	import { ApiError } from '$lib/api/client';
	import { downloadArchive, journalExportUrl } from '$lib/api/export';
	import { getJournal } from '$lib/api/adminPrompts';
	import type { Journal } from '$lib/api/journals';
	import { strings } from '$lib/strings';

	/**
	 * The Steward's version of `(journaler)/export`: same one primary action, plus the
	 * year-range/era filters and the note that a Steward's export reaches further than the
	 * elder's own — it can see drafts and the trash, so the file it produces does too.
	 */

	const journalId = page.params.id ?? '';

	let journal = $state<Journal | null>(null);
	let fromYear = $state('');
	let toYear = $state('');
	let eraLabel = $state('');
	let working = $state(false);
	let done = $state(false);
	let error = $state('');
	let loaded = false;

	$effect(() => {
		if (loaded) return;
		loaded = true;
		getJournal(journalId)
			.then((loadedJournal) => (journal = loadedJournal))
			.catch(
				(caught) => (error = caught instanceof ApiError ? caught.detail : strings.errors.generic)
			);
	});

	async function download(): Promise<void> {
		if (working) return;
		working = true;
		done = false;
		error = '';
		try {
			const url = journalExportUrl(journalId, {
				occurredFrom: fromYear ? `${fromYear}-01-01` : undefined,
				occurredTo: toYear ? `${toYear}-12-31` : undefined,
				eraLabel: eraLabel.trim() || undefined
			});
			await downloadArchive(url, 'journal-export.zip');
			done = true;
		} catch (caught) {
			error = caught instanceof ApiError ? caught.detail : strings.errors.generic;
		} finally {
			working = false;
		}
	}
</script>

<svelte:head><title>{strings.titles.adminExport}</title></svelte:head>

<main class="mx-auto flex max-w-2xl flex-col gap-6 p-6">
	<a class="flex min-h-touch items-center underline" href={resolve('/admin')}>
		{strings.admin.back}
	</a>

	{#if error}
		<p data-testid="admin-export-error">{error}</p>
	{/if}

	{#if journal}
		<h1 class="text-2xl font-semibold" data-testid="admin-export-heading">
			{strings.exportArchive.adminHeading(journal.journaler_display_name)}
		</h1>
		<p class="text-neutral-700">{strings.exportArchive.explain}</p>
		<p class="text-neutral-700">{strings.exportArchive.adminNote}</p>

		<button
			type="button"
			class="min-h-touch-lg w-full rounded-2xl bg-neutral-900 text-xl font-semibold text-white disabled:opacity-60"
			onclick={download}
			disabled={working}
			data-testid="admin-export-submit"
		>
			{working ? strings.exportArchive.working : strings.exportArchive.action}
		</button>

		{#if done}
			<p role="status" class="text-lg" data-testid="admin-export-done">
				{strings.exportArchive.done}
			</p>
		{/if}

		<details class="rounded-xl border border-neutral-300 p-4">
			<summary
				class="flex min-h-touch items-center text-lg"
				data-testid="admin-export-part-disclosure"
			>
				{strings.exportArchive.partHeading}
			</summary>
			<div class="mt-4 flex flex-col gap-4">
				<p class="text-neutral-700">{strings.exportArchive.partExplain}</p>
				<label class="flex flex-col gap-2">
					<span>{strings.memoryDate.fromLabel}</span>
					<input
						class="min-h-touch rounded-xl border border-neutral-400 px-4 text-lg"
						type="number"
						inputmode="numeric"
						bind:value={fromYear}
						data-testid="admin-export-from-year"
					/>
				</label>
				<label class="flex flex-col gap-2">
					<span>{strings.memoryDate.toLabel}</span>
					<input
						class="min-h-touch rounded-xl border border-neutral-400 px-4 text-lg"
						type="number"
						inputmode="numeric"
						bind:value={toYear}
						data-testid="admin-export-to-year"
					/>
				</label>
				<label class="flex flex-col gap-2">
					<span>{strings.exportArchive.eraFilterLabel}</span>
					<input
						class="min-h-touch rounded-xl border border-neutral-400 px-4 text-lg"
						type="text"
						bind:value={eraLabel}
						data-testid="admin-export-era"
					/>
				</label>
			</div>
		</details>
	{:else if !error}
		<p>{strings.admin.loading}</p>
	{/if}
</main>
