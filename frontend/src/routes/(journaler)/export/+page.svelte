<script lang="ts">
	import { ApiError } from '#lib/api/client.ts';
	import { downloadArchive, journalExportUrl } from '#lib/api/export.ts';
	import { strings } from '#lib/strings.ts';
	import { db } from '#lib/sync/db.ts';
	import { readAuth } from '#lib/sync/session.ts';

	/**
	 * The Journaler's own download. One primary action (UX-PRINCIPLES §3) — no entry-picking
	 * UI here, since choosing among hundreds of checkboxes is the opposite of that. The
	 * optional year/era filter is a `<details>` disclosure, off by default.
	 */

	let journalId = $state<string | null>(null);
	let fromYear = $state('');
	let toYear = $state('');
	let eraLabel = $state('');
	let working = $state(false);
	let done = $state(false);
	let error = $state('');

	$effect(() => {
		void readAuth(db).then((auth) => (journalId = auth?.journal_id ?? null));
	});

	async function download(): Promise<void> {
		if (journalId === null || working) return;
		working = true;
		done = false;
		error = '';
		try {
			const url = journalExportUrl(journalId, {
				occurredFrom: fromYear ? `${fromYear}-01-01` : undefined,
				occurredTo: toYear ? `${toYear}-12-31` : undefined,
				eraLabel: eraLabel.trim() || undefined
			});
			await downloadArchive(url, 'my-journal.zip');
			done = true;
		} catch (caught) {
			error = caught instanceof ApiError ? caught.detail : strings.errors.generic;
		} finally {
			working = false;
		}
	}
</script>

<svelte:head><title>{strings.titles.export}</title></svelte:head>

<!-- A <section>, not a <main>: the journaler layout already wraps every screen in the one
	 `main` landmark, and a second one nested inside it leaves a screen-reader user with two
	 "main content" destinations and no way to tell which is the page (UX-PRINCIPLES §20;
	 caught by a11y.spec.ts's "one main, one h1" sweep). -->
<section class="mx-auto flex max-w-2xl flex-col gap-6 p-6">
	<h1 class="text-2xl font-semibold">{strings.exportArchive.action}</h1>
	<p class="text-neutral-700">{strings.exportArchive.explain}</p>

	{#if error}
		<p role="status" data-testid="export-error">{error}</p>
	{/if}

	<button
		type="button"
		class="min-h-touch-lg w-full rounded-2xl bg-neutral-900 text-xl font-semibold text-white disabled:opacity-60"
		onclick={download}
		disabled={journalId === null || working}
		data-busy={working ? '' : undefined}
		data-testid="export-submit"
	>
		{working ? strings.exportArchive.working : strings.exportArchive.action}
	</button>

	{#if done}
		<p role="status" class="text-lg" data-testid="export-done">{strings.exportArchive.done}</p>
	{/if}

	<details class="rounded-xl border border-neutral-300 p-4">
		<summary class="flex min-h-touch items-center text-lg" data-testid="export-part-disclosure">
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
					data-testid="export-from-year"
				/>
			</label>
			<label class="flex flex-col gap-2">
				<span>{strings.memoryDate.toLabel}</span>
				<input
					class="min-h-touch rounded-xl border border-neutral-400 px-4 text-lg"
					type="number"
					inputmode="numeric"
					bind:value={toYear}
					data-testid="export-to-year"
				/>
			</label>
			<label class="flex flex-col gap-2">
				<span>{strings.exportArchive.eraFilterLabel}</span>
				<input
					class="min-h-touch rounded-xl border border-neutral-400 px-4 text-lg"
					type="text"
					bind:value={eraLabel}
					data-testid="export-era"
				/>
			</label>
		</div>
	</details>
</section>
