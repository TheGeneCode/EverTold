<script lang="ts">
	import { onMount, type Snippet } from 'svelte';
	import { fetchHelpContact, type HelpContact } from '#lib/api/auth.ts';
	import { reserveBottomBarSpace } from '#lib/shell/bottomBar.ts';
	import { strings } from '#lib/strings.ts';

	/**
	 * Everything below a shell's header, for both the Journaler and the Viewer: the `<main>`, the
	 * fixed bottom region (§14 help footer + tab grid) and the help-contact fetch. `<main>`'s
	 * padding and the measured container live together because that padding is only correct while
	 * it reads the height `reserveBottomBarSpace` publishes (see `bottomBar.ts` for the history).
	 */
	interface Props {
		/** The screen content. */
		children: Snippet;
		/** The `BottomTab`s. */
		tabs: Snippet;
	}

	let { children, tabs }: Props = $props();

	let help = $state<HelpContact | null>(null);

	onMount(() => {
		fetchHelpContact()
			.then((contact) => (help = contact))
			.catch(() => {
				// A missing help footer must never block writing or reading (UX-PRINCIPLES §14):
				// stay null and render nothing rather than surfacing an error nobody can act on.
			});
	});
</script>

<main class="mx-auto w-full max-w-2xl px-4 pb-[calc(var(--bottom-bar,10rem)+1rem)]">
	{@render children()}
</main>

<!-- The help footer and the tab bar share one fixed region pinned to the bottom of the
 viewport; `--bottom-bar` (published by `reserveBottomBarSpace`, which measures this element)
 is what <main> reserves so content never hides behind it — a constant could not, now that
 the bar wraps onto a second row at large font scales. The bottom inset keeps both clear of
 the iPhone home indicator (app.html sets viewport-fit=cover). -->
<div
	class="no-print fixed inset-x-0 bottom-0 border-t border-neutral-300 bg-white pb-[env(safe-area-inset-bottom)]"
	{@attach reserveBottomBarSpace}
>
	{#if help}
		<div
			class="mx-auto flex max-w-2xl justify-center px-4 py-1 text-center"
			data-testid="help-footer"
		>
			{#if help.phone}
				<a class="flex min-h-touch items-center underline" href={`tel:${help.phone}`}>
					{strings.journaler.needHelpCall(help.steward_name)}
				</a>
			{:else}
				<span class="flex min-h-touch items-center">
					{strings.journaler.needHelpNoPhone(help.steward_name)}
				</span>
			{/if}
		</div>
	{/if}

	<!-- A grid, not a wrapping flex row, is the other half of the finding-2 fix: at a large OS
	 font scale the tabs no longer fit across a phone, and a fixed-position row that
	 overflows sideways puts a tab somewhere nothing can scroll to. `auto-fit`/`minmax` packs
	 as many tabs per row as actually fit — 4 across at 100% scale, 2 across at 200% — rather
	 than a plain `flex-wrap`'s one-per-row collapse, which was ITSELF a regression: it grew
	 the bar to well over half the screen, leaving so little room above it that a normal-sized
	 card could no longer be scrolled clear of it either. `minmax`'s `5.5rem` floor scales
	 with the root font, so the column count adapts at any scale rather than being pinned to
	 one breakpoint. -->
	<nav
		aria-label={strings.nav.mainLabel}
		class="mx-auto grid max-w-2xl grid-cols-[repeat(auto-fit,minmax(5.5rem,1fr))]"
	>
		{@render tabs()}
	</nav>
</div>
