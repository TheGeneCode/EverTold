<script lang="ts">
	import { liveQuery } from 'dexie';
	import { holdDuringPress } from '#lib/shell/pressHold.svelte.ts';
	import { db, type PendingUpload } from '#lib/sync/db.ts';
	import { pendingForEntry, releaseStuck } from '#lib/sync/uploads.ts';
	import { strings } from '#lib/strings.ts';
	import { formatClock } from '#lib/voice/clock.ts';

	/**
	 * The recordings and photos still on this device for one entry — queued and stuck alike. Rows
	 * vanish by themselves once the upload is confirmed (`liveQuery`). Nothing here deletes an upload
	 * except `releaseStuck`, offered only after the person has saved a copy in this session.
	 */
	let { entryId, refreshKey = 0 }: { entryId: string | null; refreshKey?: number } = $props();

	let live = $state<PendingUpload[]>([]);
	const held = holdDuringPress(() => live);
	const rows = $derived(held.current);
	/** Row ids whose copy link was clicked this session — unlocks the release button. */
	let copied = $state<Record<string, boolean>>({});
	let releaseError = $state('');

	$effect(() => {
		// `refreshKey` is read so a fresh queue write re-subscribes even before Dexie notifies.
		void refreshKey;
		const id = entryId;
		if (id === null) {
			live = [];
			return;
		}
		const subscription = liveQuery(() => pendingForEntry(db, id)).subscribe({
			next: (next) => (live = next),
			error: (caught) => console.error('pending uploads query failed', caught)
		});
		return () => subscription.unsubscribe();
	});

	/** One object URL per row, revoked when the row list changes or the component goes away. */
	const urls = $derived(rows.map((row) => ({ id: row.id, url: URL.createObjectURL(row.blob) })));
	$effect(() => {
		const current = urls;
		return () => current.forEach((u) => URL.revokeObjectURL(u.url));
	});

	function urlFor(id: string): string {
		return urls.find((u) => u.id === id)?.url ?? '';
	}

	const isPhoto = (row: PendingUpload): boolean => row.mime.startsWith('image/');

	function stuckCopy(status: number | null, photo: boolean): string {
		if (photo) {
			switch (status) {
				case 413:
					return strings.photos.stuck.tooBig;
				case 415:
					return strings.photos.stuck.format;
				case 409:
					return strings.photos.stuck.full;
				case 404:
					return strings.photos.stuck.gone;
				default:
					return strings.photos.stuck.other;
			}
		}
		switch (status) {
			case 413:
				return strings.voice.stuck.tooBig;
			case 415:
				return strings.voice.stuck.format;
			case 404:
			case 409:
				return strings.voice.stuck.gone;
			default:
				return strings.voice.stuck.other;
		}
	}

	function extension(row: PendingUpload): string {
		return row.filename.split('.').pop() ?? 'webm';
	}

	async function release(id: string): Promise<void> {
		releaseError = '';
		try {
			await releaseStuck(db, id);
		} catch (caught) {
			console.error('release failed', caught);
			releaseError = strings.errors.generic;
		}
	}
</script>

{#if rows.length > 0}
	<section class="mt-4 flex flex-col gap-3" data-testid="pending-uploads">
		<h2 class="text-xl font-semibold">{strings.uploads.pendingHeading}</h2>
		<ul class="flex flex-col gap-3">
			{#each rows as row (row.id)}
				{const photo = $derived(isPhoto(row))}
				<li
					class="flex flex-col gap-2 rounded-xl border border-neutral-300 p-4"
					data-testid={photo ? 'pending-photo' : 'pending-recording'}
				>
					{#if photo}
						<img
							src={urlFor(row.id)}
							alt={strings.photos.pendingAlt}
							width={row.width ?? undefined}
							height={row.height ?? undefined}
							class="h-auto max-h-64 w-full rounded-lg object-contain"
						/>
					{:else}
						<audio controls preload="metadata" src={urlFor(row.id)} class="w-full"></audio>
						{#if row.duration_ms !== null}
							<span class="text-neutral-700">{formatClock(row.duration_ms)}</span>
						{/if}
					{/if}
					<p class="text-neutral-700" data-testid="pending-status">
						{row.state === 'stuck'
							? stuckCopy(row.last_status, photo)
							: strings.voice.waitingToSend}
					</p>
					<!-- eslint-disable svelte/no-navigation-without-resolve -- a blob: download, not a route -->
					<a
						class="flex min-h-touch items-center justify-center rounded-xl border border-neutral-400 px-4 text-lg"
						href={urlFor(row.id)}
						download={`${photo ? 'photo' : 'recording'}.${extension(row)}`}
						onclick={() => (copied[row.id] = true)}
						data-testid="pending-save-copy"
					>
						{strings.voice.saveCopy}
					</a>
					<!-- eslint-enable svelte/no-navigation-without-resolve -->
					{#if row.state === 'stuck' && copied[row.id]}
						<button
							class="min-h-touch w-full rounded-xl border border-neutral-400 px-4 text-lg"
							onclick={() => release(row.id)}
							data-testid="pending-release"
						>
							{strings.voice.releaseCopy}
						</button>
					{/if}
				</li>
			{/each}
		</ul>
		{#if releaseError}
			<p data-testid="pending-error">{releaseError}</p>
		{/if}
	</section>
{/if}
