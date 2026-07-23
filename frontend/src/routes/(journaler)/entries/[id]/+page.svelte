<script lang="ts">
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { resolve } from '$app/paths';
	import { entryBadge, entryHeading } from '$lib/journaler/entryDisplay';
	import type { MirrorEntry } from '$lib/sync/db';
	import { getEntry, trashEntry } from '$lib/sync/entries';
	import { strings } from '$lib/strings';

	let entry = $state<MirrorEntry | null>(null);
	let failed = $state(false);
	let error = $state<string | null>(null);

	$effect(() => {
		const id = page.params.id;
		if (!id) {
			failed = true;
			return;
		}
		// A miss is "not in this device's mirror", which covers gone, never-visible, and
		// not-pulled-yet alike. Kind copy, never a crash: the elder did nothing wrong by
		// following an old link.
		getEntry(id)
			.then((found) => {
				if (found === undefined) failed = true;
				else entry = found;
			})
			.catch(() => (failed = true));
	});

	const badge = $derived(entry === null ? null : entryBadge(entry));

	const occurred = $derived.by(() => {
		if (entry === null) return null;
		const { occurred_precision, occurred_start, occurred_end, era_label } = entry;
		if (occurred_precision === 'era' && era_label) return strings.memoryDate.summaryEra(era_label);
		if (occurred_precision === 'exact' && occurred_start)
			return strings.memoryDate.summaryExact(new Date(occurred_start).toLocaleDateString());
		if (occurred_precision === 'year' && occurred_start)
			return strings.memoryDate.summaryYear(new Date(occurred_start).getUTCFullYear());
		if (occurred_precision === 'range' && occurred_start && occurred_end)
			return strings.memoryDate.summaryRange(
				new Date(occurred_start).getUTCFullYear(),
				new Date(occurred_end).getUTCFullYear()
			);
		return strings.memoryDate.summaryUnknown;
	});

	async function trash(): Promise<void> {
		if (entry === null) return;
		try {
			await trashEntry(entry.id);
			// No confirmation dialog (§12): the trash *is* the undo, and it holds for 30 days.
			await goto(resolve('/journal'));
		} catch {
			error = strings.errors.generic;
		}
	}
</script>

<svelte:head><title>{strings.titles.entry}</title></svelte:head>

{#if entry}
	<article class="mt-4" data-testid="entry-read">
		<div class="flex flex-wrap items-baseline gap-3">
			<h1 class="text-2xl font-semibold">{entryHeading(entry)}</h1>
			{#if badge}
				<span
					class="rounded-full bg-neutral-200 px-3 py-1 text-base text-neutral-800"
					data-testid={badge.testId}
				>
					{badge.label}
				</span>
			{/if}
		</div>

		{#if occurred}
			<p class="mt-1 text-neutral-600">{occurred}</p>
		{/if}

		<!-- pre-wrap so the writer's own paragraph breaks survive exactly as typed. -->
		<p
			class="mt-6 text-lg leading-relaxed break-words whitespace-pre-wrap"
			data-testid="entry-body-read"
		>
			{entry.body}
		</p>

		<a
			class="mt-8 flex min-h-touch-lg w-full items-center justify-center rounded-2xl bg-neutral-900 px-6 text-xl font-semibold text-white"
			href={resolve('/(journaler)/entries/[id]/edit', { id: entry.id })}
			data-testid="entry-edit-link"
		>
			{strings.journal.edit}
		</a>

		<!-- Deliberately far from the primary action and visually separated (§12): moving a
			 memory to the trash must never be a mis-tap away from editing it. -->
		<div class="mt-16 border-t border-neutral-300 pt-6">
			<button
				type="button"
				class="min-h-touch w-full rounded-xl border border-neutral-400 text-neutral-700"
				onclick={trash}
				data-testid="entry-trash"
			>
				{strings.journal.remove}
			</button>
			{#if error}
				<p class="mt-2 text-neutral-700" role="status">{error}</p>
			{/if}
		</div>
	</article>
{:else if failed}
	<p class="mt-4" data-testid="entry-read-error">{strings.errors.generic}</p>
{:else}
	<p class="mt-4" data-testid="entry-read-loading">{strings.errors.loading}</p>
{/if}
