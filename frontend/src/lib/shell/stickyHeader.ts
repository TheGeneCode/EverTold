/**
 * Keep the header's controls on screen — but only while the screen can afford them.
 *
 * Both shells pin the tab bar to the bottom of the viewport (`bottomBar.ts`) and leave the
 * header in ordinary document flow. That asymmetry was never a decision: the decision on record
 * is only that Search belongs in the header rather than in a sixth tab, which does not fit at
 * 200% font scale (see `(journaler)/+layout.svelte`'s own comment). Persistence simply was not
 * carried across with it, so Search and Settings — the header's only two doorways — scroll off
 * the top of any journal longer than a screen, and an elder deep in a long journal pays a full
 * scroll back to the top for either of them (BACKLOG.md #7, UX-PRINCIPLES §19).
 *
 * Pinning it unconditionally would trade that friction for something worse. At 200% OS font
 * scale on a 390x664 phone the bottom bar alone already takes about half the viewport
 * (docs/UX-AUDIT.md finding #4), and permanently spending the header's height on top of that
 * leaves almost nothing between the two — the same "little to no visible content" that finding
 * is about. So stickiness is conditional on measured room, and the fallback when there is none
 * is exactly today's behaviour: friction, never a stranded elder. The header/nav density
 * redesign ticketed in `docs/FUTURE-IDEAS.md` is what actually reclaims that combination.
 *
 * Measured rather than guessed at with a media query, for the same reason `bottomBar.ts` exists:
 * both regions are sized in rem, so their heights move with the OS font scale and with the XL
 * text toggle, and the bar's own row count changes with viewport width. No constant and no
 * breakpoint is right at every scale.
 *
 * A Svelte action rather than a copy in each layout: the Journaler's header and the Viewer's are
 * different markup with the same job, and a second copy of the rule is a second thing to forget
 * when one of them changes.
 */

/**
 * The share of the viewport the header and the bottom bar may take between them before the
 * header must give up its place. Half leaves the reader at least half a screen of content at
 * every scale — comfortably clear on a phone at 100% and with the XL toggle on, and comfortably
 * exceeded at the 200%-scale phone combination finding #4 describes.
 */
const CHROME_BUDGET = 0.5;

/** The CSS default the layouts' own `pb-[calc(var(--bottom-bar,10rem)+1rem)]` falls back to. */
const BAR_FALLBACK_REM = 10;

export function stickyHeader(node: HTMLElement): { destroy(): void } {
	const root = document.documentElement;

	/**
	 * The fixed bottom region's height, as `bottomBar.ts` last published it. The header mounts
	 * first (it is earlier in the DOM), so on the very first pass there may be nothing published
	 * yet; falling back to the CSS default rather than to zero keeps that first answer the
	 * conservative one, and the `MutationObserver` below corrects it as soon as the bar reports.
	 */
	const barHeight = (): number => {
		const published = Number.parseFloat(getComputedStyle(root).getPropertyValue('--bottom-bar'));
		if (Number.isFinite(published)) return published;
		return BAR_FALLBACK_REM * Number.parseFloat(getComputedStyle(root).fontSize);
	};

	const apply = () => {
		const viewportHeight = root.clientHeight;
		const chrome = node.getBoundingClientRect().height + barHeight();
		// `> 0` guards the pre-layout pass: a zero-height viewport would fail every budget and
		// flash the header out of position on screens that can well afford it.
		const affordable = viewportHeight > 0 && chrome <= viewportHeight * CHROME_BUDGET;
		// An attribute, not an inline style: the styling itself (background, z-index, the rule
		// that stops content showing through) belongs in `routes/layout.css` beside the rest of
		// the shell's chrome, not smuggled in from TypeScript.
		if (affordable) node.setAttribute('data-shell-header', 'sticky');
		else node.removeAttribute('data-shell-header');
	};

	apply();

	// The header's own height changes when its controls wrap (a Steward's extra link, a long
	// journaler name in the Viewer's switcher); the viewport's changes on rotation and on a
	// desktop resize; the root's font size changes with the XL toggle, which moves both. None of
	// those fire a window resize event on their own, and observing the document element catches
	// the ones the header node alone would miss.
	const observer = new ResizeObserver(apply);
	observer.observe(node);
	observer.observe(root);

	// `--bottom-bar` is a custom property written to `root.style` by `reserveBottomBarSpace`, and
	// a custom property changing fires no event of any kind. The bar grows after first paint more
	// than once — the help footer arrives with its fetch, and the tabs rewrap at a large font
	// scale — and each time it does, the room left for the header changes with it.
	const barWatch = new MutationObserver(apply);
	barWatch.observe(root, { attributeFilter: ['style'] });

	return {
		destroy() {
			observer.disconnect();
			barWatch.disconnect();
			// Unlike `bottomBar.ts`'s deliberately-retained `--bottom-bar`, this one *is* cleared:
			// the attribute lives on this node, which is going away with it, so there is no shared
			// state for a sibling shell's instance to inherit or to have wiped.
			node.removeAttribute('data-shell-header');
		}
	};
}
