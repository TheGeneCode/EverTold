<script lang="ts">
	import { page } from '$app/state';
	import { resolve } from '$app/paths';
	import { findPair, keepBoth, keepOne, pendingConflicts } from '#lib/sync/conflicts.ts';
	import type { ConflictPair } from '#lib/sync/conflicts.ts';
	import { strings } from '#lib/strings.ts';

	let pair = $state<ConflictPair | null>(null);
	let loaded = $state(false);
	let working = $state(false);
	/** The confirmation text once a choice has been carried out, else null. */
	let done = $state<string | null>(null);
	let error = $state<string | null>(null);

	$effect(() => {
		void load(page.params.id);
	});

	async function load(id: string | undefined): Promise<void> {
		pair = null;
		done = null;
		error = null;
		loaded = false;
		if (id === undefined) {
			loaded = true;
			return;
		}
		try {
			pair = findPair(await pendingConflicts(), id) ?? null;
		} catch {
			// Treated as "nothing to decide" rather than an error screen: the writer cannot act
			// on a mirror problem, and the next sync re-offers the choice if it is still open.
			pair = null;
		}
		loaded = true;
	}

	/**
	 * Run one resolution and hold the outcome on screen.
	 *
	 * Guarded against a double tap: both choices write, and running one twice would trash an
	 * entry the writer only meant to trash once.
	 */
	async function act(run: (chosen: ConflictPair) => Promise<void>, message: string): Promise<void> {
		const chosen = pair;
		if (chosen === null || working || done !== null) return;
		working = true;
		error = null;
		try {
			await run(chosen);
			done = message;
		} catch {
			error = strings.errors.generic;
		} finally {
			working = false;
		}
	}
</script>

<svelte:head><title>{strings.titles.conflict}</title></svelte:head>

<h1 class="mt-4 text-2xl font-semibold">{strings.conflicts.title}</h1>

{#if done !== null}
	<p class="mt-6 text-lg" role="status" data-testid="conflict-done">{done}</p>
	<a
		class="mt-6 inline-flex min-h-touch items-center underline"
		href={resolve('/(journaler)/journal')}
	>
		{strings.conflicts.back}
	</a>
{:else if pair !== null}
	<p class="mt-2 text-neutral-700">{strings.conflicts.intro}</p>

	<!-- Side by side where there is room, stacked on a phone. Both bodies are shown in full:
		 nobody can choose between two memories from a truncated preview. -->
	<div class="mt-6 grid gap-4 sm:grid-cols-2">
		<section class="rounded-2xl border border-neutral-300 p-4" data-testid="conflict-version-kept">
			<h2 class="text-lg font-semibold">{strings.conflicts.versionKept}</h2>
			<p class="mt-3 leading-relaxed break-words whitespace-pre-wrap">{pair.kept.body}</p>
			<button
				type="button"
				class="mt-4 min-h-touch-lg w-full rounded-xl border border-neutral-400"
				disabled={working}
				onclick={() =>
					act((chosen) => keepOne(chosen, chosen.kept.id), strings.conflicts.doneKeptOne)}
				data-testid="conflict-keep-kept"
			>
				{strings.conflicts.keepThis}
			</button>
		</section>

		<section class="rounded-2xl border border-neutral-300 p-4" data-testid="conflict-version-other">
			<h2 class="text-lg font-semibold">{strings.conflicts.versionOther}</h2>
			<p class="mt-3 leading-relaxed break-words whitespace-pre-wrap">{pair.other.body}</p>
			<button
				type="button"
				class="mt-4 min-h-touch-lg w-full rounded-xl border border-neutral-400"
				disabled={working}
				onclick={() =>
					act((chosen) => keepOne(chosen, chosen.other.id), strings.conflicts.doneKeptOne)}
				data-testid="conflict-keep-other"
			>
				{strings.conflicts.keepThis}
			</button>
		</section>
	</div>

	<!-- Visually primary because it is the only choice that discards nothing. -->
	<button
		type="button"
		class="mt-6 flex min-h-touch-lg w-full items-center justify-center rounded-2xl bg-neutral-900 px-6 text-xl font-semibold text-white"
		disabled={working}
		onclick={() => act(keepBoth, strings.conflicts.doneKeptBoth)}
		data-testid="conflict-keep-both"
	>
		{strings.conflicts.keepBoth}
	</button>

	{#if working}
		<p class="mt-3 text-neutral-700" role="status" data-busy>{strings.conflicts.working}</p>
	{/if}
	{#if error !== null}
		<p class="mt-3 text-neutral-700" role="status" data-testid="conflict-error">{error}</p>
	{/if}
{:else if loaded}
	<p class="mt-6" data-testid="conflict-none">{strings.conflicts.none}</p>
	<a
		class="mt-6 inline-flex min-h-touch items-center underline"
		href={resolve('/(journaler)/journal')}
	>
		{strings.conflicts.back}
	</a>
{:else}
	<p class="mt-6" data-testid="conflict-loading" data-busy>{strings.errors.loading}</p>
{/if}
