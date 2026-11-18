<script lang="ts">
	import { strings } from '#lib/strings.ts';

	/**
	 * The banner `/write` shows when it has picked up an unfinished story rather than opening a
	 * blank page. §13: it says plainly what happened and that nothing was lost, and it is a
	 * status strip, never a dialog — §11 bans the unsaved-changes modal outright.
	 *
	 * The "Start a new story instead" escape hatch does NOT live here. It has to stay reachable
	 * even after "Don't show me this again" is ticked and this banner stops rendering forever —
	 * so the caller (`/write`) renders that link itself, next to the heading, for as long as a
	 * draft is resumed, independent of whether this notice is showing. One deliberate v1 limit:
	 * once ticked there is no elder-facing way to un-tick it (clearing site data is the only
	 * reset) — the same shape as every other `evertold.*` local preference, and not worth a
	 * settings row for a banner somebody has explicitly asked never to see again.
	 */
	let {
		writtenOn,
		onclose,
		onnevershow
	}: {
		writtenOn: string;
		onclose: () => void;
		onnevershow: () => void;
	} = $props();

	function handleNeverShowChange(event: Event): void {
		if ((event.currentTarget as HTMLInputElement).checked) onnevershow();
	}
</script>

<div
	role="status"
	aria-live="polite"
	class="no-print relative mb-4 rounded-xl border border-amber-300 bg-amber-50 p-4"
	data-testid="resume-draft-notice"
>
	<p class="pr-14">{strings.resumeDraft.notice(writtenOn)}</p>
	<button
		type="button"
		class="absolute top-2 right-2 min-h-touch min-w-touch"
		aria-label={strings.resumeDraft.dismiss}
		data-testid="resume-draft-dismiss"
		onclick={onclose}
	>
		✕
	</button>
	<label class="mt-3 flex min-h-touch items-center gap-3">
		<input
			type="checkbox"
			class="h-6 w-6"
			data-testid="resume-draft-never"
			onchange={handleNeverShowChange}
		/>
		<span>{strings.resumeDraft.neverAgain}</span>
	</label>
</div>
