<script lang="ts">
	import { onMount } from 'svelte';
	import { page } from '$app/state';
	import Marked from '#lib/components/Marked.svelte';
	import { entryHeading, memoryDateSummary } from '#lib/journaler/entryDisplay.ts';
	import { clearRecent, readRecent, rememberSearch } from '#lib/search/recent.ts';
	import { runSearch } from '#lib/search/run.ts';
	import type { Mark, SearchHit, SearchResult } from '#lib/search/types.ts';
	import { strings } from '#lib/strings.ts';

	/**
	 * The search screen, rendered by both shells.
	 *
	 * One component and two thin route wrappers, not two screens. The Viewer's `/search` and the
	 * Journaler's `/find` differ only in where a result leads and whether a draft can appear, and
	 * a second copy is how one of them ends up missing a fix the other got.
	 *
	 * Searching happens on submit, never per keystroke: a debounced live search re-renders the
	 * page while an elder is still reading the previous result (§10), and the form element is
	 * what makes the iOS keyboard say "Search" without any key handling.
	 */

	let {
		readHref,
		homeHref,
		homeLabel,
		showDraftBadge = false
	}: {
		/** Where a hit leads — each shell has its own reading view at its own path. */
		readHref: (hit: SearchHit) => string;
		homeHref: string;
		homeLabel: string;
		/** A Journaler sees their own unpublished stories in results; a Viewer never does. */
		showDraftBadge?: boolean;
	} = $props();

	let query = $state('');
	let result = $state<SearchResult | null>(null);
	let busy = $state(false);
	/** The query `result` belongs to — the empty state names it, so it cannot be the live box. */
	let submitted = $state('');
	let recent = $state<string[]>([]);
	let failed = $state(false);
	/**
	 * Which search is the current one.
	 *
	 * Two can be in flight at once — a double-tap on Search, or a manual submit racing the `?q=`
	 * run on mount — and the network decides which answers first. Without a ticket the slower,
	 * older response lands last and wins, leaving results for one query on screen while the links
	 * under them carry another. A tremor turning into the wrong answer is exactly the failure §4
	 * is about, so only the newest search may write anything.
	 */
	let newest = 0;

	const total = $derived(
		result === null ? 0 : result.groups.reduce((count, group) => count + group.hits.length, 0)
	);

	onMount(() => {
		recent = readRecent();
		// Arriving from the field on My Journal, the words are already typed — landing on an empty
		// box holding them and waiting to be asked again would be the app forgetting what it was
		// just told.
		const initial = page.url.searchParams.get('q') ?? '';
		if (initial.trim() !== '') {
			query = initial;
			void search(initial);
		}
	});

	/**
	 * Run one search and show it.
	 *
	 * `runSearch` already falls back to this device on anything it can fall back from, so a
	 * rejection here is the one case it re-throws: a 401. That is reported rather than swallowed
	 * — the root layout only re-checks the session at boot, so a silently dropped rejection would
	 * leave a tap on Search with no visible effect at all, which §13 forbids more strongly than
	 * it dislikes an error line. `busy` clears either way: a spinner that never stops is worse
	 * than either.
	 */
	async function search(raw: string): Promise<void> {
		const trimmed = raw.trim();
		if (trimmed === '') return;
		const ticket = ++newest;
		busy = true;
		failed = false;
		rememberSearch(trimmed);
		recent = readRecent();
		try {
			const found = await runSearch(trimmed);
			if (ticket !== newest) return;
			// Adopted together, never separately: `submitted` names the result in the empty state
			// and rides along in every hit's `?q=`, so a moment where it describes a different
			// search than the one on screen is a link that highlights the wrong word.
			//
			// It is the result's own `query` — what was really searched, markup already stripped —
			// so the screen never reports back words it ignored, and the reading view is handed the
			// same words to emphasise. Falling back to what was typed covers the queries both
			// sources answer without searching at all (`!!!`, or markup and nothing else): there is
			// no searched query to name there, and "Nothing here mentions" followed by empty quotes
			// would be the app failing to say what it did.
			submitted = found.query === '' ? trimmed : found.query;
			result = found;
			// The box is the plainest possible answer to "what is it looking for?" (§7) — an elder
			// who pasted a formatted word can see the formatting is gone rather than guess why the
			// answer looks wrong. Left alone when nothing was stripped, so an ordinary search never
			// has its text rewritten under the cursor.
			if (submitted !== trimmed) query = submitted;
		} catch {
			if (ticket !== newest) return;
			submitted = trimmed;
			failed = true;
		} finally {
			// Only the newest search may stop the spinner — an older one finishing would say
			// "done" while the current one is still running.
			if (ticket === newest) busy = false;
		}
	}

	async function submit(event: SubmitEvent): Promise<void> {
		event.preventDefault();
		await search(query);
	}

	async function repeat(previous: string): Promise<void> {
		query = previous;
		await search(previous);
	}

	function forget(): void {
		clearRecent();
		recent = [];
	}

	/**
	 * A hit's heading, with only the marks that still line up with it.
	 *
	 * `title_marks` are offsets into the title exactly as it is stored, while `entryHeading`
	 * trims — so a title saved as "  Ruth" would shift every offset by two, and `Marked` would
	 * quietly drop the emphasis as out of range. The stored title is therefore rendered as-is
	 * whenever there is one (leading spaces collapse in HTML anyway), and the untitled fallback
	 * is authored copy with nothing in it to mark.
	 */
	function heading(hit: SearchHit): { text: string; marks: readonly Mark[] } {
		const title = hit.title ?? '';
		if (title.trim() === '') return { text: entryHeading(hit), marks: [] };
		return { text: title, marks: hit.title_marks };
	}

	/** The reading view marks the same words, so it is handed the query rather than an offset. */
	function hitHref(hit: SearchHit): string {
		return `${readHref(hit)}?q=${encodeURIComponent(submitted)}`;
	}
</script>

<svelte:head><title>{strings.titles.search}</title></svelte:head>

<h1 class="mt-4 text-2xl font-semibold">{strings.search.heading}</h1>

<form class="mt-4 flex flex-col gap-3" onsubmit={submit}>
	<!-- A real visible label (§5): a placeholder disappears the moment somebody starts typing,
		 which is exactly when they are least sure what the box wanted. -->
	<label class="text-lg" for="search-input">{strings.search.label}</label>
	<input
		id="search-input"
		type="search"
		inputmode="search"
		enterkeyhint="search"
		autocomplete="off"
		class="min-h-touch-lg w-full rounded-2xl border-2 border-neutral-400 px-4 text-xl"
		placeholder={strings.search.placeholder}
		bind:value={query}
		data-testid="search-input"
	/>
	<button
		type="submit"
		class="flex min-h-touch-lg w-full items-center justify-center rounded-2xl bg-neutral-900 px-6 text-xl font-semibold text-white"
		disabled={busy}
		data-busy={busy ? '' : undefined}
		data-testid="search-submit"
	>
		{busy ? strings.search.searching : strings.search.submit}
	</button>
</form>

{#if result === null && !failed}
	{#if recent.length > 0}
		<!-- Only before the first result: once there are stories on screen the screen has one job
			 (§7), and a shortcut list under them is a second thing to read past. -->
		<section class="mt-8">
			<h2 class="text-xl font-semibold">{strings.search.recentHeading}</h2>
			<ul class="mt-3 flex flex-col gap-2">
				{#each recent as previous (previous)}
					<li>
						<button
							type="button"
							class="min-h-touch w-full rounded-xl border border-neutral-300 px-4 text-left text-lg"
							onclick={() => repeat(previous)}
							data-testid="search-recent"
						>
							{previous}
						</button>
					</li>
				{/each}
			</ul>
			<button
				type="button"
				class="mt-3 min-h-touch rounded-xl border border-neutral-400 px-4"
				onclick={forget}
				data-testid="search-recent-clear"
			>
				{strings.search.recentClear}
			</button>
		</section>
	{:else}
		<!-- §18: the idle state teaches what the box is for rather than sitting empty. -->
		<p class="mt-8 text-lg text-neutral-700" data-testid="search-idle">{strings.search.idleHint}</p>
	{/if}
{/if}

{#if failed}
	<p class="mt-6 text-lg" role="status" data-testid="search-error">{strings.errors.generic}</p>
{/if}

{#if result}
	{#if result.source === 'device' && result.groups.length > 0}
		<!-- A quiet chip, never red and never a dialog (§13): what is on this device *is* a
			 result. Absent for server results, because "this is normal" needs no chip — and
			 absent when nothing matched, because an empty set has nothing to qualify. -->
		<p
			class="mt-6 inline-block rounded-full bg-neutral-100 px-3 py-1 text-neutral-700"
			role="status"
			data-testid="search-source"
		>
			{strings.search.sourceDevice}
		</p>
	{/if}

	{#if result.truncated}
		<p class="mt-2 text-neutral-700" data-testid="search-truncated">
			{strings.search.truncated}
		</p>
	{/if}

	{#if result.groups.length === 0}
		<div class="mt-8" data-testid="search-empty">
			<p class="text-lg">{strings.search.noResults(submitted)}</p>
			<p class="mt-2 text-neutral-700">{strings.search.noResultsHint}</p>
			<!-- Never a dead end (§7): the way back is on the screen that found nothing. -->
			<!-- `homeHref` is the output of `resolve()` in whichever route wrapper mounted this
				 screen. The lint rule only recognises that call when it sits at the `href` itself,
				 and re-resolving an already-resolved path is what would actually be wrong here.
				 Same for the hit links below. -->
			<!-- eslint-disable-next-line svelte/no-navigation-without-resolve -->
			<a class="mt-4 inline-flex min-h-touch items-center underline" href={homeHref}>{homeLabel}</a>
		</div>
	{:else}
		<p class="mt-6 text-neutral-700" data-testid="search-count">
			{strings.search.resultCount(total)}
		</p>

		<!-- Groups arrive in rank order and hits within a group are already ranked; re-sorting
			 here would quietly bury the strongest match. -->
		{#each result.groups as group (group.journal_id)}
			<section class="mt-8">
				<!-- Rendered even for a single group: a reader holding one grant still benefits from
					 knowing whose journal a story is in, and a heading that appears only sometimes is
					 the reflow §10 forbids. -->
				<h2 class="text-xl font-semibold" data-testid="search-group">
					{strings.search.groupHeading(group.journaler_display_name)}
				</h2>

				<ul class="mt-3 flex flex-col gap-5">
					{#each group.hits as hit (hit.entry_id)}
						{const shown = $derived(heading(hit))}
						<li>
							<!-- As with the empty-state link above: `readHref` already resolved this.
								 Disabled for the whole element rather than one line, because the `href`
								 is not the first attribute and `-next-line` would land on `<a` itself. -->
							<!-- eslint-disable svelte/no-navigation-without-resolve -->
							<a
								class="flex min-h-touch-lg flex-col gap-1 rounded-2xl border border-neutral-300 p-4"
								href={hitHref(hit)}
								data-testid="search-hit"
							>
								<span class="flex flex-wrap items-baseline gap-3">
									<span class="text-xl font-semibold">
										<Marked text={shown.text} marks={shown.marks} />
									</span>
									{#if showDraftBadge && hit.status === 'draft'}
										<span
											class="rounded-full bg-neutral-200 px-3 py-1 text-base text-neutral-800"
											data-testid="search-badge-draft"
										>
											{strings.search.badgeDraft}
										</span>
									{/if}
								</span>
								<span class="text-neutral-600">{memoryDateSummary(hit)}</span>
								<span class="text-lg leading-relaxed break-words">
									<Marked text={hit.snippet.text} marks={hit.snippet.marks} />
								</span>
								<span class="underline">{strings.search.open}</span>
							</a>
							<!-- eslint-enable svelte/no-navigation-without-resolve -->
						</li>
					{/each}
				</ul>
			</section>
		{/each}
	{/if}
{/if}
