<script lang="ts">
	import { resolve } from '$app/paths';
	import { ApiError } from '$lib/api/client';
	import { getBackupStatus, type BackupStatus } from '$lib/api/adminBackups';
	import { banner, remedy, targetSummary } from '$lib/admin/backupHealth';
	import { strings } from '$lib/strings';

	let status = $state<BackupStatus | null>(null);
	let error = $state('');
	let loaded = false;

	$effect(() => {
		if (loaded) return;
		loaded = true;
		void refresh();
	});

	async function refresh() {
		try {
			status = await getBackupStatus();
		} catch (caught) {
			error = caught instanceof ApiError ? caught.detail : strings.errors.generic;
		}
	}

	function thresholdCopy(target: string): string {
		return target === 'litestream'
			? strings.admin.backupThresholdLitestream
			: strings.admin.backupThresholdRestic;
	}

	function targetName(target: string): string {
		return target === 'litestream'
			? strings.admin.backupNameLitestream
			: strings.admin.backupNameRestic;
	}
</script>

<svelte:head><title>{strings.titles.backups}</title></svelte:head>

<main class="mx-auto flex max-w-3xl flex-col gap-8 p-6" data-testid="admin-backups">
	<a class="flex min-h-touch items-center underline" href={resolve('/admin')}>
		{strings.admin.back}
	</a>

	<h1 class="text-2xl font-semibold">{strings.admin.backupsHeading}</h1>
	<p class="text-neutral-700">{strings.admin.backupsIntro}</p>

	{#if error}
		<p data-testid="admin-error">{error}</p>
	{/if}

	{#if status === null}
		<p>{strings.admin.loading}</p>
	{:else}
		<!-- The banner is the point: it must be the loudest thing on the screen when something
			 is wrong, and completely silent when everything is fine. -->
		{#if banner(status) !== null}
			<section
				class="flex flex-col gap-2 rounded-xl border-2 border-red-600 bg-red-50 p-4 text-lg text-red-900"
				data-testid="backup-alarm"
			>
				<p class="font-semibold">{banner(status)}</p>
				<p data-testid="backup-remedy">{remedy(status)}</p>
			</section>
		{:else}
			<p data-testid="backup-healthy" class="text-lg text-green-800">
				{strings.admin.backupAllHealthy}
			</p>
		{/if}

		<ul class="flex flex-col gap-4">
			{#each status.targets as target (target.target)}
				<li
					class="flex flex-col gap-2 rounded-xl border border-neutral-300 p-4"
					data-testid="backup-target"
				>
					<span class="text-lg font-semibold">{targetName(target.target)}</span>
					<span class="text-neutral-700">{targetSummary(target)}</span>
					{#if target.repository}
						<span class="text-neutral-700">
							{strings.admin.backupRepositoryPrefix}
							{target.repository}
						</span>
					{/if}
					<span class="text-neutral-700">{thresholdCopy(target.target)}</span>
					{#if target.error}
						<span class="text-neutral-700" data-testid="backup-error">{target.error}</span>
					{/if}
				</li>
			{/each}
		</ul>

		<section class="flex flex-col gap-2 border-t border-neutral-300 pt-4">
			<h2 class="text-xl font-semibold">{strings.admin.backupRestoreDrillHeading}</h2>
			<p class="text-neutral-700">{strings.admin.backupRestoreDrillBody}</p>
		</section>
	{/if}
</main>
