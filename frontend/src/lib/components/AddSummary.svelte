<script lang="ts">
	/**
	 * The "add something" row that opens an admin disclosure: a round badge with a plus, then the
	 * label. One component so the touch size, icon and `aria-hidden` stay identical on every
	 * admin screen that uses it. Render it as the first child of a `<details>`.
	 */
	let { testid, label }: { testid: string; label: string } = $props();
</script>

<summary class="flex min-h-touch items-center gap-3 text-lg font-semibold" data-testid={testid}>
	<span
		class="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-neutral-800 text-white"
		aria-hidden="true"
	>
		<svg
			width="16"
			height="16"
			viewBox="0 0 24 24"
			fill="none"
			stroke="currentColor"
			stroke-width="2.5"
			stroke-linecap="round"
		>
			<path d="M12 5v14" />
			<path d="M5 12h14" />
		</svg>
	</span>
	{label}
</summary>
