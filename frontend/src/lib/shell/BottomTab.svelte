<script lang="ts">
	import type { Snippet } from 'svelte';

	/**
	 * One tab in a shell's bottom bar. Both shells' tabs share one look (§22): worded, ≥48px
	 * (`min-h-touch-lg`), icon above label, `min-w-0` + `break-words` so a long label (the
	 * Viewer's "Mary's journal") wraps inside its grid cell at 200% font scale instead of
	 * widening the bar. `current` is the caller's to compute: most tabs match their path
	 * exactly, the Viewer's journal tab matches a prefix.
	 */
	interface Props {
		href: string;
		current: boolean;
		testid: string;
		label: string;
		/** SVG children only (`<path>`, `<circle>`); this component owns the `<svg>` element. */
		icon: Snippet;
		/** Extra content after the label — the Journaler's Questions badge. */
		children?: Snippet;
	}

	let { href, current, testid, label, icon, children }: Props = $props();
</script>

<!-- Callers pass `resolve(...)` output; the rule cannot see through the prop. -->
<!-- eslint-disable svelte/no-navigation-without-resolve -->
<a
	{href}
	class="flex min-h-touch-lg min-w-0 flex-col items-center justify-center gap-1 px-1 text-center text-neutral-600 aria-[current=page]:font-semibold aria-[current=page]:text-neutral-900"
	aria-current={current ? 'page' : undefined}
	data-testid={testid}
>
	<svg
		width="24"
		height="24"
		viewBox="0 0 24 24"
		fill="none"
		stroke="currentColor"
		stroke-width="2"
		stroke-linecap="round"
		stroke-linejoin="round"
		aria-hidden="true"
	>
		{@render icon()}
	</svg>
	<span class="break-words">{label}</span>
	{@render children?.()}
</a>
<!-- eslint-enable svelte/no-navigation-without-resolve -->
