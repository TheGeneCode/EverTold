/**
 * Keep the room reserved at the foot of the page equal to the room the fixed bottom bar
 * actually takes.
 *
 * Both shells pin the help footer and the tab bar to the bottom of the viewport, and both used
 * to reserve space for them with a fixed `pb-40` (10rem). That number is only ever right at one
 * font size. Phase 1's manual pass on a real Pixel 9 at maximum Display size *and* maximum Font
 * size found the fourth tab — My Journal — off the bottom-right of the screen with no way to
 * scroll to it: a fixed-position element contributes nothing to the document's own scroll
 * height, so there was nothing to scroll (docs/UX-AUDIT.md, finding 2, blocker). The tab bar is
 * the elder's whole map of the app (§8); a quarter of it being unreachable is a task they
 * simply cannot complete.
 *
 * The wrapping half of that fix is CSS (the bar's tabs may now flow onto a second row rather
 * than overflow sideways). This is the other half: once the bar can be two rows tall, no
 * constant can reserve the right amount, so the bar measures itself and publishes its height as
 * `--bottom-bar` for `<main>`'s padding to read. Falls back to 10rem in the CSS itself, so a
 * first paint before the observer has run is never *less* room than the old constant gave.
 *
 * A Svelte action rather than a copy in each layout: the Journaler's bar and the Viewer's bar
 * are different markup with the same job, and a second copy of the measurement is a second
 * thing to forget when one of them changes.
 */
export function reserveBottomBarSpace(node: HTMLElement): { destroy(): void } {
	const root = document.documentElement;
	const publishHeight = () => {
		root.style.setProperty('--bottom-bar', `${node.getBoundingClientRect().height}px`);
	};

	publishHeight();
	// Height changes with the OS font scale, with the XL text toggle, and with the help footer
	// arriving after its fetch resolves — all of which happen after first paint, and none of
	// which fire a resize event on the window.
	const observer = new ResizeObserver(publishHeight);
	observer.observe(node);

	return {
		destroy() {
			observer.disconnect();
			// Deliberately does NOT `removeProperty`: `--bottom-bar` lives on the shared
			// `documentElement`, not on `node`, and a Journaler-with-grants can navigate between
			// the two shells (the Family tab, "back to your own journal"). If the incoming
			// shell's instance happens to mount before this one tears down, clearing the
			// property here would wipe its already-correct value and fall back to the CSS
			// default (`10rem`) until something next resizes the bar — which, on a tall,
			// wrapped 200%-scale bar, is the exact under-reservation finding 2 exists to
			// prevent. Leaving the stale value in place is harmless: every mount publishes its
			// own height synchronously before anything paints, so it is overwritten immediately
			// whenever a new instance exists, and a lingering unused custom property costs
			// nothing when one doesn't.
		}
	};
}
