<script lang="ts">
	import { db, type PendingUpload } from '#lib/sync/db.ts';
	import { engine } from '#lib/sync/engine.ts';
	import { PhotoUnreadableError, preparePhoto } from '#lib/photos/prepare.ts';
	import { holdDuringPress } from '#lib/shell/pressHold.svelte.ts';
	import { queuePhoto } from '#lib/sync/uploads.ts';
	import { strings } from '#lib/strings.ts';

	/**
	 * One secondary "Add a photo" button. Each photo is prepared on the device first and only then
	 * does `ensureEntry` run, so an unreadable file never creates an empty memory. The prepared
	 * JPEG goes to IndexedDB (`queuePhoto`) before anything touches the network. Files are handled
	 * one at a time so peak memory stays at one decoded image.
	 */
	let {
		ensureEntry,
		onqueued,
		ontakendate,
		busy = $bindable(false)
	}: {
		/** Creates the entry on first use (EntryEditor.ensureEntryId); resolves its id. */
		ensureEntry: () => Promise<string>;
		onqueued?: (row: PendingUpload) => void;
		/** The first readable EXIF date in a batch, YYYY-MM-DD. */
		ontakendate?: (taken: string) => void;
		busy?: boolean;
	} = $props();

	let input: HTMLInputElement;
	let addedCount = $state(0);
	let unreadable = $state(false);
	let failed = $state(false);
	/** Preparing takes a moment, so its result can arrive while something else is pressed. */
	const result = holdDuringPress(() => ({ addedCount, unreadable, failed }));

	async function onPicked(): Promise<void> {
		const files = Array.from(input.files ?? []);
		// Cleared at once so picking the same file again still fires `change`.
		input.value = '';
		if (files.length === 0) return;
		addedCount = 0;
		unreadable = false;
		failed = false;
		busy = true;
		let reportedDate = false;
		try {
			for (const file of files) {
				try {
					const prepared = await preparePhoto(file);
					const entryId = await ensureEntry();
					const row = await queuePhoto(db, {
						entryId,
						blob: prepared.blob,
						width: prepared.width,
						height: prepared.height
					});
					addedCount++;
					onqueued?.(row);
					if (!reportedDate && prepared.takenDate) {
						reportedDate = true;
						ontakendate?.(prepared.takenDate);
					}
				} catch (caught) {
					if (caught instanceof PhotoUnreadableError) {
						unreadable = true;
					} else {
						console.error('adding a photo failed', caught);
						failed = true;
					}
				}
			}
		} finally {
			busy = false;
			if (addedCount > 0) void engine.syncNow();
		}
	}
</script>

<button
	type="button"
	class="min-h-touch w-full rounded-xl border border-neutral-400 px-4 text-lg"
	disabled={busy}
	onclick={() => input.click()}
	data-busy={busy ? '' : undefined}
	data-testid="photo-add"
>
	{busy ? strings.photos.preparing : strings.photos.add}
</button>
<!-- No `capture` attribute, so iOS offers "Take Photo" and "Photo Library". `image/*` (not
	 `image/heic`) makes iOS Safari hand over a JPEG. -->
<input
	type="file"
	accept="image/*"
	multiple
	class="hidden"
	tabindex="-1"
	aria-hidden="true"
	bind:this={input}
	onchange={onPicked}
	data-testid="photo-input"
/>
{#if result.current.addedCount > 0}
	<p class="mt-2" role="status" aria-live="polite" data-testid="photo-status">
		{strings.photos.added(result.current.addedCount)}
	</p>
{/if}
{#if result.current.unreadable || result.current.failed}
	<div class="mt-2 text-red-800" role="alert" data-testid="photo-error">
		{#if result.current.unreadable}<p>{strings.photos.unreadable}</p>{/if}
		{#if result.current.failed}<p>{strings.photos.addFailed}</p>{/if}
	</div>
{/if}
