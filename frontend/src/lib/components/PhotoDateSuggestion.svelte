<script lang="ts">
	import type { MemoryDate } from '#lib/journaler/fields.ts';
	import { calendarDateLabel } from '#lib/journaler/entryDisplay.ts';
	import { strings } from '#lib/strings.ts';

	/**
	 * "Use that date?" — offered, never applied silently (scan dates lie). The day is formatted with
	 * `calendarDateLabel`, the same formatter the reading views use, so the banner and the saved
	 * memory name the same day in every time zone.
	 */
	let {
		suggestion,
		onaccept,
		ondismiss
	}: { suggestion: MemoryDate; onaccept: () => void; ondismiss: () => void } = $props();

	const when = $derived(
		suggestion.occurred_start === null
			? ''
			: calendarDateLabel(suggestion.occurred_start, { dateStyle: 'long' })
	);
</script>

<div
	role="region"
	aria-label={strings.photos.useDate}
	class="mt-4 rounded-xl border border-neutral-400 p-4"
	data-testid="photo-date-suggestion"
>
	<p class="text-lg">{strings.photos.dateSuggestion(when)}</p>
	<div class="mt-3 flex flex-wrap gap-3">
		<button
			type="button"
			class="min-h-touch rounded-xl bg-neutral-900 px-4 text-lg text-white"
			onclick={onaccept}
			data-testid="photo-date-accept"
		>
			{strings.photos.useDate}
		</button>
		<button
			type="button"
			class="min-h-touch rounded-xl border border-neutral-400 px-4 text-lg"
			onclick={ondismiss}
			data-testid="photo-date-dismiss"
		>
			{strings.photos.noThanks}
		</button>
	</div>
</div>
