<script lang="ts">
	import type { ImportConflict } from '#lib/api/imports.ts';

	/** A titled list of archive records for the import diff screen (conflicts, replacements). */
	let {
		heading,
		intro,
		rows,
		testid,
		rowTestid,
		labelFor
	}: {
		heading: string;
		intro: string;
		rows: ImportConflict[];
		testid: string;
		rowTestid: string;
		labelFor: (collection: string) => string;
	} = $props();
</script>

<section class="flex flex-col gap-3">
	<h2 class="text-xl font-semibold">{heading}</h2>
	<p class="text-neutral-700">{intro}</p>
	<ul class="flex flex-col gap-2" data-testid={testid}>
		{#each rows as row (row.collection + row.key)}
			<li class="rounded-xl border border-neutral-300 p-3" data-testid={rowTestid}>
				<span class="font-semibold">{row.title ?? labelFor(row.collection)}</span>
				<span class="block text-neutral-700">{row.reason}</span>
			</li>
		{/each}
	</ul>
</section>
