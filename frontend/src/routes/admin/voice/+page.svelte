<script lang="ts">
	import { UPSTREAM_SOURCE_URL } from '#lib/about.ts';
	import { helperSeenLabel } from '#lib/admin/transcriber.ts';
	import {
		fetchAdminFeatures,
		patchAdminFeatures,
		type AdminFeatures,
		type AdminFeaturesPatch
	} from '#lib/api/features.ts';
	import { refreshFeatures } from '#lib/features/store.svelte.ts';
	import { strings } from '#lib/strings.ts';

	const GUIDE_URL = `${UPSTREAM_SOURCE_URL}/blob/main/docs/ops/TRANSCRIPTION.md`;

	type SwitchKey = 'voice_recording' | 'transcription_switch';

	let server = $state<AdminFeatures | null>(null);
	let error = $state('');
	let saved = $state(false);
	let loaded = false;

	$effect(() => {
		if (loaded) return;
		loaded = true;
		fetchAdminFeatures().then(
			(value) => (server = value),
			() => (error = strings.adminVoice.loadFailed)
		);
	});

	async function toggle(key: SwitchKey, event: Event): Promise<void> {
		const checkbox = event.currentTarget as HTMLInputElement;
		const patch: AdminFeaturesPatch = { [key]: checkbox.checked };
		error = '';
		saved = false;
		try {
			server = await patchAdminFeatures(patch);
			saved = true;
			// This Steward's own device updates immediately; refreshFeatures never throws.
			await refreshFeatures();
		} catch {
			// Snap back to what the server still holds.
			checkbox.checked = server?.[key] ?? !checkbox.checked;
			error = strings.adminVoice.saveFailed;
		}
	}
</script>

<svelte:head><title>{strings.adminVoice.heading}</title></svelte:head>

<main class="mx-auto flex max-w-3xl flex-col gap-6 p-6" data-testid="admin-voice">
	<h1 class="text-2xl font-semibold">{strings.adminVoice.heading}</h1>

	{#if error}
		<p data-testid="admin-error">{error}</p>
	{/if}

	{#if server === null}
		{#if !error}<p data-busy>{strings.adminVoice.loading}</p>{/if}
	{:else}
		<section class="flex flex-col gap-2">
			<label class="flex min-h-touch items-center gap-3 text-lg">
				<input
					type="checkbox"
					class="size-6"
					checked={server.voice_recording}
					onchange={(event) => toggle('voice_recording', event)}
					data-testid="switch-voice-recording"
				/>
				<span>{strings.adminVoice.recordingLabel}</span>
			</label>
			<p class="text-neutral-700">{strings.adminVoice.recordingHelp}</p>
		</section>

		<section class="flex flex-col gap-2">
			<label class="flex min-h-touch items-center gap-3 text-lg">
				<input
					type="checkbox"
					class="size-6"
					checked={server.transcription_switch}
					onchange={(event) => toggle('transcription_switch', event)}
					data-testid="switch-transcription"
				/>
				<span>{strings.adminVoice.transcriptionLabel}</span>
			</label>
			<p class="text-neutral-700">{strings.adminVoice.transcriptionHelp}</p>
			{#if !server.transcription_host_ready}
				<p class="text-neutral-700" data-testid="host-not-ready">
					{strings.adminVoice.hostNotReady}
				</p>
			{:else if server.transcription_switch}
				{#if server.transcriber_missing}
					<p class="font-semibold text-red-800" data-testid="helper-missing">
						{strings.adminVoice.helperMissing}
					</p>
				{/if}
				<p class="text-neutral-700" data-testid="helper-seen">
					{helperSeenLabel(server.transcriber_last_contact_at)}
				</p>
				{#if server.recordings_waiting > 0}
					<p class="text-neutral-700" data-testid="recordings-waiting">
						{strings.adminVoice.recordingsWaiting(server.recordings_waiting)}
					</p>
				{/if}
				{#if server.transcriber_missing}
					<!-- eslint-disable svelte/no-navigation-without-resolve -- external guide URL, not a SvelteKit route -->
					<a
						class="flex min-h-touch items-center underline"
						href={GUIDE_URL}
						rel="noopener noreferrer"
						data-testid="helper-guide"
					>
						{strings.adminVoice.helperGuide}
					</a>
					<!-- eslint-enable svelte/no-navigation-without-resolve -->
				{/if}
			{/if}
		</section>

		<p class="min-h-6 text-neutral-700" role="status" data-testid="voice-saved">
			{saved ? strings.adminVoice.saved : ''}
		</p>
	{/if}
</main>
