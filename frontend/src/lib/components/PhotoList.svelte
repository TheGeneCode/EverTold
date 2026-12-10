<script lang="ts">
	import type { Attachment } from '#lib/api/attachments.ts';
	import PhotoAttachment from '#lib/components/PhotoAttachment.svelte';
	import { strings } from '#lib/strings.ts';

	interface Props {
		photos: Attachment[];
		/** Journaler-only; absent for Viewers. */
		actions?: { online: boolean; onchanged: () => void };
	}

	let { photos, actions }: Props = $props();

	/** Photos taken off in this session, kept on screen with "Put it back". Without this, the pull
	 *  that follows a trash removes the photo from `entry.attachments` and unmounts the undo. */
	let removed = $state<Attachment[]>([]);
	const removedIds = $derived(new Set(removed.map((a) => a.id)));
	const shown = $derived(
		[...photos.filter((p) => !removedIds.has(p.id)), ...removed].sort(
			(a, b) => a.position - b.position || a.created_at.localeCompare(b.created_at)
		)
	);

	function onremoved(attachment: Attachment): void {
		removed = [...removed.filter((r) => r.id !== attachment.id), attachment];
	}

	function onrestored(id: string): void {
		removed = removed.filter((r) => r.id !== id);
		actions?.onchanged();
	}
</script>

{#if shown.length > 0}
	<section
		aria-label={strings.photos.photosLabel}
		class="mt-6 flex flex-col gap-6"
		data-print="photos"
		data-testid="photo-list"
	>
		{#each shown as photo (photo.id)}
			<PhotoAttachment
				attachment={photo}
				removed={removedIds.has(photo.id)}
				actions={actions ? { ...actions, onremoved, onrestored } : undefined}
			/>
		{/each}
	</section>
{/if}
