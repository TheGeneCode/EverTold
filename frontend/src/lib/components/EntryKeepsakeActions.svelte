<script lang="ts">
	import { downloadArchive, entryExportUrl } from '#lib/api/export.ts';
	import { strings } from '#lib/strings.ts';

	let { entryId }: { entryId: string } = $props();

	let exportError = $state('');

	async function saveAsFile(): Promise<void> {
		exportError = '';
		try {
			await downloadArchive(entryExportUrl(entryId), 'memory.zip');
		} catch {
			exportError = strings.errors.generic;
		}
	}
</script>

<!-- The print keepsake actions: printing the page as-is, or saving this one memory as
	 its own file. Both no-print — neither belongs on the paper it produces. -->
<div class="no-print mt-6 flex flex-col gap-3">
	<button
		type="button"
		class="min-h-touch w-full rounded-xl border border-neutral-400"
		onclick={() => window.print()}
		data-testid="entry-print"
	>
		{strings.exportArchive.entryPrint}
	</button>
	<button
		type="button"
		class="min-h-touch w-full rounded-xl border border-neutral-400"
		onclick={saveAsFile}
		data-testid="entry-export"
	>
		{strings.exportArchive.entrySave}
	</button>
	{#if exportError}
		<p class="text-neutral-700" role="status">{exportError}</p>
	{/if}
</div>
