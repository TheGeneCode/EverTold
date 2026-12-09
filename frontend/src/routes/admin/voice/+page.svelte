<script lang="ts">
	import {
		fetchAdminFeatures,
		patchAdminFeatures,
		type AdminFeatures,
		type AdminFeaturesPatch
	} from '#lib/api/features.ts';
	import { refreshFeatures } from '#lib/features/store.svelte.ts';
	import { strings } from '#lib/strings.ts';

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
		{#if !error}<p>{strings.adminVoice.loading}</p>{/if}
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
			{/if}
		</section>

		<p class="min-h-6 text-neutral-700" role="status" data-testid="voice-saved">
			{saved ? strings.adminVoice.saved : ''}
		</p>
	{/if}
</main>
