<script lang="ts">
	import { onMount } from 'svelte';
	import { afterNavigate } from '$app/navigation';
	import { resolve } from '$app/paths';
	import { entryHeading } from '#lib/journaler/entryDisplay.ts';
	import { holdDuringPress } from '#lib/shell/pressHold.svelte.ts';
	import { engine } from '#lib/sync/engine.ts';
	import { pendingConflicts, type ConflictPair } from '#lib/sync/conflicts.ts';
	import { strings } from '#lib/strings.ts';

	let live = $state<ConflictPair[]>([]);
	const held = holdDuringPress(() => live);
	const pairs = $derived(held.current);

	async function reload(): Promise<void> {
		try {
			live = await pendingConflicts();
		} catch {
			// A mirror that will not open is not something the writer can act on, and this is a
			// footnote on someone else's screen (UX-PRINCIPLES §14): stay silent and try again on
			// the next sync rather than putting an error above their story.
		}
	}

	onMount(() => {
		void reload();
		// A conflict copy only ever enters the mirror during a sync cycle, so the engine's state
		// changes are exactly when this can become true — and when resolving it makes it false.
		return engine.subscribe(() => void reload());
	});

	// Resolving a conflict offline changes nothing about the engine's state, so navigating back
	// from the resolution screen needs its own re-check or the banner would linger.
	afterNavigate(() => void reload());
</script>

{#if pairs.length > 0}
	<!-- Amber, not red: nothing is wrong and nothing was lost. `role="status"` announces it
		 without stealing focus — this is never a dialog and never gates writing. -->
	<div
		role="status"
		aria-live="polite"
		class="no-print mb-4 rounded-xl border border-amber-300 bg-amber-50 p-4"
		data-testid="conflict-notice"
	>
		<p>
			{pairs.length === 1
				? strings.conflicts.noticeOne(entryHeading(pairs[0].kept))
				: strings.conflicts.noticeMany(pairs.length)}
		</p>
		<a
			class="mt-2 inline-flex min-h-touch items-center underline"
			href={resolve('/(journaler)/conflicts/[id]', { id: pairs[0].other.id })}
			data-testid="conflict-notice-action"
		>
			{strings.conflicts.noticeAction}
		</a>
	</div>
{/if}
