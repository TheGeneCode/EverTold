<script lang="ts">
	import { strings } from '#lib/strings.ts';

	/**
	 * The one way a windowed mirror list grows (`sync/mirror.ts::MirrorWindow`). The caller
	 * renders it only while its window reports `has_more`, and widens the window on tap.
	 *
	 * Full width and touch-lg tall (§4), secondary styling so it never competes with a screen's
	 * one primary action (§7).
	 */
	let { onclick, testid }: { onclick: () => void; testid: string } = $props();
</script>

<button
	type="button"
	class="mt-6 min-h-touch-lg w-full rounded-2xl border-2 border-neutral-400 px-6 text-xl"
	{onclick}
	data-testid={testid}
>
	{strings.journal.showOlder}
</button>
