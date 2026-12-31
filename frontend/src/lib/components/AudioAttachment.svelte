<script lang="ts">
	import {
		attachmentBlobUrl,
		retryTranscription,
		setTranscript,
		trashAttachment,
		type Attachment
	} from '#lib/api/attachments.ts';
	import { AttachmentAction } from '#lib/attachments/action.svelte.ts';
	import { features } from '#lib/features/store.svelte.ts';
	import { holdDuringPress } from '#lib/shell/pressHold.svelte.ts';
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

	/** Refreshed after every sync cycle, and it decides which status line shows. */
	const transcriber = holdDuringPress(() => ({
		on: features.transcription,
		missing: features.transcriberMissing
	}));
	const view = $derived(
		transcriptView(attachment, transcriber.current.on, transcriber.current.missing)
	);
	const duration = $derived(formatDuration(attachment.duration_ms));
	const transcript = $derived(attachment.transcript ?? '');
	const inBody = $derived(
		actions?.bodyText !== undefined && alreadyInBody(actions.bodyText, transcript)
	);
	const canRetry = $derived(
		transcriber.current.on &&
			(view === 'failed' || (view === 'none' && attachment.transcript_source !== 'journaler'))
	);

	let editing = $state(false);
	let draft = $state('');
	let removed = $state(false);
	const action = new AttachmentAction(strings.voice.actionFailed, () => actions?.onchanged());

	function startEditing(): void {
		draft = transcript;
		action.error = '';
		editing = true;
	}

	async function saveWords(): Promise<void> {
		if (await action.run(() => setTranscript(attachment.id, draft), 'save')) editing = false;
	}

	async function retry(): Promise<void> {
		await action.run(() => retryTranscription(attachment.id), 'retry');
	}

	async function remove(): Promise<void> {
		if (await action.run(() => trashAttachment(attachment.id), 'remove')) removed = true;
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
		{:else if view === 'waiting'}
			<p class="mt-3 text-neutral-600" data-testid="audio-waiting">{strings.voice.wordsLater}</p>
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
						disabled={action.busy || !actions.online}
						onclick={saveWords}
						data-busy={action.running === 'save' ? '' : undefined}
						data-testid="audio-save-words"
					>
						{action.running === 'save' ? strings.busy.saving : strings.voice.saveWords}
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
						disabled={action.busy || !actions.online}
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
						disabled={action.busy || !actions.online}
						onclick={retry}
						data-busy={action.running === 'retry' ? '' : undefined}
						data-testid="audio-retry"
					>
						{action.running === 'retry' ? strings.busy.working : strings.voice.tryAgain}
					</button>
				{/if}

				<button
					type="button"
					class="min-h-touch rounded-xl border border-neutral-400 px-4 text-lg disabled:opacity-50"
					disabled={action.busy || !actions.online}
					onclick={remove}
					data-busy={action.running === 'remove' ? '' : undefined}
					data-testid="audio-remove"
				>
					{action.running === 'remove' ? strings.busy.removing : strings.voice.removeRecording}
				</button>
			</div>

			{#if !actions.online}
				<p class="no-print mt-2 text-neutral-600" data-testid="audio-needs-connection">
					{strings.voice.needsConnection}
				</p>
			{/if}
			{#if action.error}
				<p class="mt-2 text-red-800" role="alert" data-testid="audio-error">{action.error}</p>
			{/if}
		{/if}
	{/if}
</div>
