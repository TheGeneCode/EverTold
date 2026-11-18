<script lang="ts">
	import Marked from '#lib/components/Marked.svelte';
	import { markAll, terms } from '#lib/search/highlight.ts';

	/**
	 * A story's body, with the words somebody searched for emphasised.
	 *
	 * One component for both reading views. The Journaler's and the Viewer's differ in what they
	 * let you *do* with a memory and in nothing about how it reads, so the body — its wrapping,
	 * its highlighting, and where it scrolls to — is shared rather than kept in step by hand.
	 *
	 * `query` comes from `?q=` rather than from the offsets the search result carried: the story
	 * may have been edited between the search and the tap, and re-finding the words in the text
	 * that is actually on screen is right in both cases where a stale offset would be wrong.
	 * Marking runs on the *uncollapsed* body, unlike `makeSnippet` — the reading view shows the
	 * real thing, paragraph breaks and all, which is why `whitespace-pre-wrap` stays.
	 */
	let { text, query = '', testId }: { text: string; query?: string; testId: string } = $props();

	let bodyEl = $state<HTMLParagraphElement | null>(null);

	const marks = $derived(query.trim() === '' ? [] : markAll(text, terms(query)));

	// Runs after the marks are in the DOM, and only ever scrolls *down to* a match — never away
	// from one. A `?q=` that matches nothing (the story was edited between the search and the
	// tap) leaves the page exactly where it opened rather than jumping to the top, because
	// arriving somewhere unexpected is worse than arriving without the highlight.
	//
	// `behavior: 'auto'`, not `'smooth'`: §6 allows no motion beyond what is necessary, and a
	// smooth scroll down a long body is a screen that moves while somebody starts to read it.
	$effect(() => {
		if (marks.length === 0) return;
		const first = bodyEl?.querySelector('mark');
		first?.scrollIntoView({ block: 'center', behavior: 'auto' });
	});
</script>

<!-- pre-wrap so the writer's own paragraph breaks survive exactly as typed. -->
<p
	bind:this={bodyEl}
	class="mt-6 text-lg leading-relaxed break-words whitespace-pre-wrap"
	data-testid={testId}
>
	<Marked {text} {marks} />
</p>
