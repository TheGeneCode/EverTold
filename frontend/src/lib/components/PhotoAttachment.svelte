<script lang="ts">
	import {
		attachmentBlobUrl,
		restoreAttachment,
		setCaption,
		trashAttachment,
		type Attachment
	} from '#lib/api/attachments.ts';
	import { AttachmentAction } from '#lib/attachments/action.svelte.ts';
	import { holdDuringPress } from '#lib/shell/pressHold.svelte.ts';
	import { strings } from '#lib/strings.ts';

	interface Props {
		attachment: Attachment;
		/** Journaler-only; absent for Viewers. */
		actions?: {
			online: boolean;
			onchanged: () => void;
			onremoved: (attachment: Attachment) => void;
			onrestored: (id: string) => void;
		};
		/** Shown as "Taken off" with Put it back (PhotoList decides). */
		removed?: boolean;
	}

	let { attachment, actions, removed = false }: Props = $props();

	const action = new AttachmentAction(strings.photos.actionFailed, () => actions?.onchanged());

	let editing = $state(false);
	let draft = $state('');
	let failed = $state(false);
	let retry = $state(0);
	/** An image can fail, or come back on reconnect, at any moment. */
	const unavailable = holdDuringPress(() => failed);

	// Photo bytes are never cached offline: when the image fails, come back to it on reconnect.
	$effect(() => {
		const onOnline = (): void => {
			if (failed) {
				failed = false;
				retry++;
			}
		};
		window.addEventListener('online', onOnline);
		return () => window.removeEventListener('online', onOnline);
	});

	function startEditing(): void {
		draft = attachment.caption ?? '';
		action.error = '';
		editing = true;
	}

	async function saveCaption(): Promise<void> {
		const words = draft.trim();
		if (await action.run(() => setCaption(attachment.id, words === '' ? null : words), 'save')) {
			editing = false;
		}
	}

	async function remove(): Promise<void> {
		if (await action.run(() => trashAttachment(attachment.id), 'remove'))
			actions?.onremoved(attachment);
	}

	async function putBack(): Promise<void> {
		if (await action.run(() => restoreAttachment(attachment.id), 'restore'))
			actions?.onrestored(attachment.id);
	}
</script>

{#if removed}
	<div class="rounded-xl border border-neutral-300 p-4" data-testid="photo-removed">
		<p class="text-lg">{strings.photos.removed}</p>
		<button
			type="button"
			class="mt-3 min-h-touch rounded-xl border border-neutral-400 px-4 text-lg disabled:opacity-50"
			disabled={action.busy || !actions?.online}
			onclick={putBack}
			data-busy={action.running === 'restore' ? '' : undefined}
			data-testid="photo-put-back"
		>
			{action.running === 'restore' ? strings.busy.working : strings.photos.putBack}
		</button>
		{#if action.error}
			<p class="mt-2 text-red-800" role="alert" data-testid="photo-error">{action.error}</p>
		{/if}
	</div>
{:else}
	<figure class="flex flex-col gap-2" data-print="photo" data-testid="photo-attachment">
		{#key retry}
			<img
				src={attachmentBlobUrl(attachment.id)}
				alt={attachment.caption ?? strings.photos.altFallback}
				width={attachment.width ?? undefined}
				height={attachment.height ?? undefined}
				loading="lazy"
				decoding="async"
				class="h-auto w-full rounded-lg"
				class:hidden={unavailable.current}
				onerror={() => (failed = true)}
				data-testid="photo-image"
			/>
		{/key}
		{#if unavailable.current}
			<p class="text-neutral-600" data-testid="photo-unavailable">
				{navigator.onLine ? strings.photos.unavailable : strings.photos.unavailableOffline}
			</p>
		{/if}

		{#if attachment.caption && !editing}
			<figcaption class="text-lg" data-testid="photo-caption">{attachment.caption}</figcaption>
		{/if}

		{#if actions}
			{#if editing}
				<label class="no-print flex flex-col gap-1">
					<span class="text-lg">{strings.photos.captionLabel}</span>
					<textarea
						maxlength="2000"
						class="min-h-24 w-full rounded-xl border border-neutral-400 p-3 text-lg"
						style="font-size: 1.125rem"
						bind:value={draft}
						data-testid="photo-caption-edit"></textarea>
				</label>
			{/if}

			<div class="no-print flex flex-wrap gap-3">
				{#if editing}
					<button
						type="button"
						class="min-h-touch rounded-xl border border-neutral-400 px-4 text-lg disabled:opacity-50"
						disabled={action.busy || !actions.online}
						onclick={saveCaption}
						data-busy={action.running === 'save' ? '' : undefined}
						data-testid="photo-caption-save"
					>
						{action.running === 'save' ? strings.busy.saving : strings.photos.saveCaption}
					</button>
					<button
						type="button"
						class="min-h-touch rounded-xl border border-neutral-400 px-4 text-lg disabled:opacity-50"
						onclick={() => (editing = false)}
						data-testid="photo-caption-cancel"
					>
						{strings.photos.cancel}
					</button>
				{:else}
					<button
						type="button"
						class="min-h-touch rounded-xl border border-neutral-400 px-4 text-lg disabled:opacity-50"
						disabled={action.busy || !actions.online}
						onclick={startEditing}
						data-testid="photo-caption-start"
					>
						{attachment.caption ? strings.photos.editCaption : strings.photos.addCaption}
					</button>
					<button
						type="button"
						class="min-h-touch rounded-xl border border-neutral-400 px-4 text-lg disabled:opacity-50"
						disabled={action.busy || !actions.online}
						onclick={remove}
						data-busy={action.running === 'remove' ? '' : undefined}
						data-testid="photo-remove"
					>
						{action.running === 'remove' ? strings.busy.removing : strings.photos.remove}
					</button>
				{/if}
			</div>

			{#if !actions.online}
				<p class="no-print text-neutral-600" data-testid="photo-needs-connection">
					{strings.photos.needsConnection}
				</p>
			{/if}
			{#if action.error}
				<p class="text-red-800" role="alert" data-testid="photo-error">{action.error}</p>
			{/if}
		{/if}
	</figure>
{/if}
