<script lang="ts">
	import {
		attachmentBlobUrl,
		retryTranscription,
		setTranscript,
		trashAttachment,
		type Attachment
	} from '#lib/api/attachments.ts';
	import { ApiError } from '#lib/api/client.ts';
	import { features } from '#lib/features/store.svelte.ts';
	import { strings } from '#lib/strings.ts';
	import { alreadyInBody, formatDuration, transcriptView } from '#lib/voice/transcript.ts';

	interface Props {
		attachment: Attachment;
		/** Journaler-only actions; absent for Viewers. */
		actions?: {
			online: boolean;
			/** Present only inside the editor. */
			bodyText?: string;
			/** Present only inside the editor. */
			oninsert?: (words: string) => void;
			/** After a REST call succeeds. */
			onchanged: () => void;
		};
	}

	let { attachment, actions }: Props = $props();

	const view = $derived(transcriptView(attachment, features.transcription));
	const duration = $derived(formatDuration(attachment.duration_ms));
	const transcript = $derived(attachment.transcript ?? '');
	const inBody = $derived(
		actions?.bodyText !== undefined && alreadyInBody(actions.bodyText, transcript)
	);
	const canRetry = $derived(
		features.transcription &&
			(view === 'failed' || (view === 'none' && attachment.transcript_source !== 'journaler'))
	);

	let editing = $state(false);
	let draft = $state('');
	let busy = $state(false);
	let error = $state('');
	let removed = $state(false);

	function startEditing(): void {
		draft = transcript;
		error = '';
		editing = true;
	}

	/** One REST call with the shared busy/error handling; the server's own kind copy wins on 409. */
	async function run(call: () => Promise<unknown>): Promise<boolean> {
		busy = true;
		error = '';
		try {
			await call();
			actions?.onchanged();
			return true;
		} catch (caught) {
			error =
				caught instanceof ApiError && caught.status === 409
					? caught.detail
					: strings.voice.actionFailed;
			return false;
		} finally {
			busy = false;
		}
	}

	async function saveWords(): Promise<void> {
		if (await run(() => setTranscript(attachment.id, draft))) editing = false;
	}

	async function retry(): Promise<void> {
		await run(() => retryTranscription(attachment.id));
	}

	async function remove(): Promise<void> {
		if (await run(() => trashAttachment(attachment.id))) removed = true;
	}
</script>

<div class="rounded-xl border border-neutral-400 p-4" data-testid="audio-attachment">
	{#if removed}
		<p class="text-lg" data-testid="audio-removed">{strings.voice.removed}</p>
	{:else}
		<p class="text-lg font-semibold">
			{strings.voice.recordingHeading}{duration ? ` · ${duration}` : ''}
		</p>
		{#if attachment.caption}
			<p class="text-neutral-600">{attachment.caption}</p>
		{/if}

		<!-- preload="none": a feed of memories must not download ten recordings over a family DSL. -->
		<audio
			controls
			preload="none"
			src={attachmentBlobUrl(attachment.id)}
			class="no-print mt-2 w-full"
			data-testid="audio-player"
		></audio>

		{#if view === 'words'}
			<p class="mt-3 text-lg leading-relaxed whitespace-pre-wrap" data-testid="audio-words">
				{transcript}
			</p>
		{:else if view === 'working'}
			<p class="mt-3 text-neutral-600" data-testid="audio-working">{strings.voice.wordsComing}</p>
		{:else if view === 'silent'}
			<p class="mt-3 text-neutral-600" data-testid="audio-silent">{strings.voice.noWordsHeard}</p>
		{:else if view === 'failed'}
			<p class="mt-3 text-neutral-600" data-testid="audio-failed">{strings.voice.wordsFailed}</p>
		{/if}

		{#if actions}
			{#if editing}
				<label class="no-print mt-3 flex flex-col gap-1">
					<span class="sr-only">{strings.voice.fixWords}</span>
					<textarea
						class="min-h-32 w-full rounded-xl border border-neutral-400 p-3 text-lg leading-relaxed"
						style="font-size: 1.125rem"
						bind:value={draft}
						data-testid="audio-words-edit"></textarea>
				</label>
			{/if}

			<div class="no-print mt-3 flex flex-wrap gap-3">
				{#if actions.oninsert && view === 'words' && !editing}
					{#if inBody}
						<p class="text-neutral-600" data-testid="audio-words-added">
							{strings.voice.wordsAdded}
						</p>
					{:else}
						<button
							type="button"
							class="min-h-touch rounded-xl bg-neutral-900 px-4 text-lg text-white"
							onclick={() => actions.oninsert?.(transcript)}
							data-testid="audio-add-words"
						>
							{strings.voice.addWords}
						</button>
					{/if}
				{/if}

				{#if editing}
					<button
						type="button"
						class="min-h-touch rounded-xl border border-neutral-400 px-4 text-lg disabled:opacity-50"
						disabled={busy || !actions.online}
						onclick={saveWords}
						data-testid="audio-save-words"
					>
						{strings.voice.saveWords}
					</button>
					<button
						type="button"
						class="min-h-touch rounded-xl border border-neutral-400 px-4 text-lg"
						onclick={() => (editing = false)}
						data-testid="audio-cancel-edit"
					>
						{strings.voice.cancel}
					</button>
				{:else}
					<button
						type="button"
						class="min-h-touch rounded-xl border border-neutral-400 px-4 text-lg disabled:opacity-50"
						disabled={busy || !actions.online}
						onclick={startEditing}
						data-testid="audio-fix-words"
					>
						{strings.voice.fixWords}
					</button>
				{/if}

				{#if canRetry && !editing}
					<button
						type="button"
						class="min-h-touch rounded-xl border border-neutral-400 px-4 text-lg disabled:opacity-50"
						disabled={busy || !actions.online}
						onclick={retry}
						data-testid="audio-retry"
					>
						{strings.voice.tryAgain}
					</button>
				{/if}

				<button
					type="button"
					class="min-h-touch rounded-xl border border-neutral-400 px-4 text-lg disabled:opacity-50"
					disabled={busy || !actions.online}
					onclick={remove}
					data-testid="audio-remove"
				>
					{strings.voice.removeRecording}
				</button>
			</div>

			{#if !actions.online}
				<p class="no-print mt-2 text-neutral-600" data-testid="audio-needs-connection">
					{strings.voice.needsConnection}
				</p>
			{/if}
			{#if error}
				<p class="mt-2 text-red-800" role="alert" data-testid="audio-error">{error}</p>
			{/if}
		{/if}
	{/if}
</div>
