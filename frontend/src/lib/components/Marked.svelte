<script lang="ts">
	import type { Mark } from '#lib/search/types.ts';

	/**
	 * Text with its matches emphasised — as text nodes, never as HTML.
	 *
	 * This component is the reason phase 1 returns `(start, end)` offsets instead of a
	 * server-rendered `<b>`. The alternative is `{@html}` on a body a family member typed
	 * freely, which is an injection hole in the least-validated field in the product. Here
	 * the text is sliced and the slices are rendered normally; nothing is ever parsed.
	 *
	 * Out-of-range or unsorted marks are ignored rather than throwing: a stale mark from a
	 * result that changed under the reader must degrade to plain text, not to a blank screen.
	 */
	let { text, marks = [] }: { text: string; marks?: readonly Mark[] } = $props();

	interface Piece {
		readonly text: string;
		readonly marked: boolean;
	}

	/**
	 * `text` cut into alternating plain and marked runs.
	 *
	 * Offsets arrive from two independent implementations (the server's Python highlighter and
	 * the device's `markAll`) and describe text that may have been edited since — so every mark
	 * is checked against *this* string rather than trusted. A mark that is reversed, out of
	 * bounds, or overlapping the previous one is dropped whole; dropping one loses an emphasis,
	 * while slicing on a bad offset would lose or duplicate the reader's own words.
	 */
	function split(value: string, ranges: readonly Mark[]): Piece[] {
		const pieces: Piece[] = [];
		let cursor = 0;
		for (const [start, end] of ranges) {
			if (start < cursor || start < 0 || end > value.length || start >= end) continue;
			if (start > cursor) pieces.push({ text: value.slice(cursor, start), marked: false });
			pieces.push({ text: value.slice(start, end), marked: true });
			cursor = end;
		}
		if (cursor < value.length) pieces.push({ text: value.slice(cursor), marked: false });
		return pieces;
	}

	const pieces = $derived(split(text, marks));
</script>

<!-- prettier-ignore -->
{#each pieces as piece, index (index)}{#if piece.marked}<mark class="rounded bg-yellow-200 px-0.5 text-neutral-900">{piece.text}</mark>{:else}{piece.text}{/if}{/each}
