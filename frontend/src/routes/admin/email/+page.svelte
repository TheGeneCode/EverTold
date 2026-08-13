<script lang="ts">
	import { resolve } from '$app/paths';
	import { ApiError } from '$lib/api/client';
	import {
		fetchEmailStatus,
		listEmailJobs,
		retryEmailJob,
		type EmailJob,
		type EmailStatus
	} from '$lib/api/adminEmail';
	import { jobStatusLabel, summaryLine } from '$lib/admin/emailHealth';
	import { strings } from '$lib/strings';

	let status = $state<EmailStatus | null>(null);
	let deadJobs = $state<EmailJob[]>([]);
	let recentJobs = $state<EmailJob[]>([]);
	let retrying = $state('');
	let error = $state('');
	let loaded = false;

	$effect(() => {
		if (loaded) return;
		loaded = true;
		void refresh();
	});

	async function refresh() {
		try {
			const [nextStatus, dead, recent] = await Promise.all([
				fetchEmailStatus(),
				listEmailJobs('dead'),
				listEmailJobs()
			]);
			status = nextStatus;
			deadJobs = dead;
			recentJobs = recent;
		} catch (caught) {
			error = caught instanceof ApiError ? caught.detail : strings.errors.generic;
		}
	}

	async function retry(jobId: string) {
		retrying = jobId;
		error = '';
		try {
			await retryEmailJob(jobId);
			await refresh();
		} catch (caught) {
			error = caught instanceof ApiError ? caught.detail : strings.errors.generic;
		} finally {
			retrying = '';
		}
	}
</script>

<svelte:head><title>{strings.titles.email}</title></svelte:head>

<main class="mx-auto flex max-w-3xl flex-col gap-8 p-6" data-testid="admin-email">
	<a class="flex min-h-touch items-center underline" href={resolve('/admin')}>
		{strings.admin.back}
	</a>

	<h1 class="text-2xl font-semibold">{strings.admin.emailHeading}</h1>

	{#if error}
		<p data-testid="admin-error">{error}</p>
	{/if}

	{#if status === null}
		<p>{strings.admin.loading}</p>
	{:else}
		<!-- When email isn't configured, this banner is the whole screen — an empty table
			 under a working-looking page would be the confusing outcome. -->
		<section class="flex flex-col gap-2" data-testid="email-status">
			<p>{summaryLine(status)}</p>
			{#if !status.configured}
				<p>{strings.admin.emailNotConfiguredHint}</p>
			{/if}
		</section>

		{#if status.configured}
			<section class="flex flex-col gap-4">
				<h2 class="text-xl font-semibold">{strings.admin.emailDeadHeading}</h2>
				{#if deadJobs.length === 0}
					<p data-testid="email-empty">{strings.admin.emailNoFailures}</p>
				{:else}
					<ul class="flex flex-col gap-3">
						{#each deadJobs as job (job.id)}
							<li
								class="flex flex-col gap-2 rounded-xl border border-neutral-300 p-4"
								data-testid="email-dead-row"
							>
								<span class="text-lg">{job.person_display_name}</span>
								<span class="text-neutral-700">{job.to}</span>
								<span class="text-neutral-700">{job.kind}</span>
								<span class="text-neutral-700">{jobStatusLabel(job)}</span>
								{#if job.error}
									<span class="text-neutral-700">{job.error}</span>
								{/if}
								<button
									class="min-h-touch w-full rounded-xl border border-neutral-400 disabled:opacity-60"
									onclick={() => retry(job.id)}
									disabled={retrying === job.id}
									data-testid="email-retry"
								>
									{strings.admin.emailRetry}
								</button>
							</li>
						{/each}
					</ul>
				{/if}
			</section>

			<section class="flex flex-col gap-4">
				<h2 class="text-xl font-semibold">{strings.admin.emailRecentHeading}</h2>
				<ul class="flex flex-col gap-3">
					{#each recentJobs as job (job.id)}
						<li
							class="flex flex-col gap-2 rounded-xl border border-neutral-300 p-4"
							data-testid="email-recent-row"
						>
							<span class="text-lg">{job.person_display_name}</span>
							<span class="text-neutral-700">{job.to}</span>
							<span class="text-neutral-700">{job.kind}</span>
							<span class="text-neutral-700">{jobStatusLabel(job)}</span>
							{#if job.error}
								<span class="text-neutral-700">{job.error}</span>
							{/if}
						</li>
					{/each}
				</ul>
			</section>
		{/if}
	{/if}
</main>
