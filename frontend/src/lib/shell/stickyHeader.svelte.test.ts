import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { stickyHeader } from '#lib/shell/stickyHeader.ts';

/**
 * `stickyHeader` is a plain-DOM Svelte action (see stickyHeader.ts) — nothing to mount, so this
 * exercises it directly against real jsdom elements, exactly as `bottomBar.svelte.test.ts` does
 * for its sibling. Routed through the `.svelte.test.ts`/`client` project (vite.config.ts)
 * because it touches `document`, `ResizeObserver` and `MutationObserver`, none of which exist
 * under the `server` project's node environment.
 *
 * This is the layer the budget rule actually lives at, so the boundary cells live here rather
 * than behind a browser (CLAUDE.md § Test layering). `e2e/ux-rules.spec.ts`'s "the header's
 * controls stay reachable however far a screen is scrolled" keeps the one representative
 * end-to-end case, where real layout decides the heights.
 */

class FakeResizeObserver implements ResizeObserver {
	static instances: FakeResizeObserver[] = [];
	callback: ResizeObserverCallback;
	observed: Element[] = [];
	disconnected = false;

	constructor(callback: ResizeObserverCallback) {
		this.callback = callback;
		FakeResizeObserver.instances.push(this);
	}
	observe(target: Element): void {
		this.observed.push(target);
	}
	unobserve(): void {}
	disconnect(): void {
		this.disconnected = true;
	}
	fire(): void {
		this.callback([] as unknown as ResizeObserverEntry[], this);
	}
}

class FakeMutationObserver implements MutationObserver {
	static instances: FakeMutationObserver[] = [];
	callback: MutationCallback;
	observed: { target: Node; options?: MutationObserverInit }[] = [];
	disconnected = false;

	constructor(callback: MutationCallback) {
		this.callback = callback;
		FakeMutationObserver.instances.push(this);
	}
	observe(target: Node, options?: MutationObserverInit): void {
		this.observed.push({ target, options });
	}
	disconnect(): void {
		this.disconnected = true;
	}
	takeRecords(): MutationRecord[] {
		return [];
	}
	fire(): void {
		this.callback([] as unknown as MutationRecord[], this);
	}
}

let realResizeObserver: typeof ResizeObserver;
let realMutationObserver: typeof MutationObserver;

beforeEach(() => {
	realResizeObserver = globalThis.ResizeObserver;
	realMutationObserver = globalThis.MutationObserver;
	FakeResizeObserver.instances = [];
	FakeMutationObserver.instances = [];
	globalThis.ResizeObserver = FakeResizeObserver as unknown as typeof ResizeObserver;
	globalThis.MutationObserver = FakeMutationObserver as unknown as typeof MutationObserver;
});

afterEach(() => {
	globalThis.ResizeObserver = realResizeObserver;
	globalThis.MutationObserver = realMutationObserver;
	document.documentElement.style.removeProperty('--bottom-bar');
	vi.restoreAllMocks();
});

/** A header `<div>` whose measured height is fixed by the test, as jsdom lays out nothing. */
function headerNode(height: number): HTMLElement {
	const node = document.createElement('header');
	vi.spyOn(node, 'getBoundingClientRect').mockReturnValue({ height } as DOMRect);
	return node;
}

/** jsdom reports `clientHeight` as 0 for everything, so the viewport is stated by the test. */
function setViewport(height: number): void {
	vi.spyOn(document.documentElement, 'clientHeight', 'get').mockReturnValue(height);
}

function setBar(height: number | null): void {
	if (height === null) document.documentElement.style.removeProperty('--bottom-bar');
	else document.documentElement.style.setProperty('--bottom-bar', `${height}px`);
}

function isSticky(node: HTMLElement): boolean {
	return node.getAttribute('data-shell-header') === 'sticky';
}

describe('stickyHeader', () => {
	describe('the chrome budget', () => {
		/**
		 * Every cell is (viewport, header, bar) → sticky. The rule is that the header and the
		 * fixed bottom bar may take at most half the viewport between them, so that whatever
		 * happens the reader keeps half a screen of content.
		 *
		 * The two "measured" rows are not invented: they are what the profiles actually report
		 * (probed 2026-09-08), and they are the pair the decision was made on. At 100% scale on
		 * an iPhone 13 the chrome is a third of the screen and pinning the header costs nothing
		 * a reader notices; at 200% OS font scale on the same phone the two regions together are
		 * *taller than the whole viewport* — docs/UX-AUDIT.md finding #4 — and pinning the header
		 * there would spend 248px of a 664px screen on chrome that is already overflowing.
		 */
		it.each([
			{ name: 'measured: iPhone 13 at 100% scale', viewport: 664, header: 65, bar: 143 },
			{ name: 'a laptop, where chrome is a rounding error', viewport: 768, header: 65, bar: 114 },
			{ name: 'exactly on budget — half is affordable', viewport: 600, header: 100, bar: 200 }
		])('pins the header when there is room ($name)', ({ viewport, header, bar }) => {
			setViewport(viewport);
			setBar(bar);
			const node = headerNode(header);

			stickyHeader(node);

			expect(isSticky(node)).toBe(true);
		});

		it.each([
			{ name: 'measured: iPhone 13 at 200% scale', viewport: 664, header: 248, bar: 391 },
			{ name: 'measured: the viewer shell at 200% scale', viewport: 664, header: 272, bar: 449 },
			{ name: 'measured: Pixel 7 at 200% scale', viewport: 839, header: 248, bar: 337 },
			{ name: 'one pixel over budget', viewport: 600, header: 100, bar: 201 },
			{ name: 'the bar alone already spends the budget', viewport: 600, header: 10, bar: 300 }
		])('leaves the header in flow when there is not ($name)', ({ viewport, header, bar }) => {
			setViewport(viewport);
			setBar(bar);
			const node = headerNode(header);

			stickyHeader(node);

			expect(isSticky(node)).toBe(false);
		});

		/**
		 * A pre-layout pass, or a backgrounded tab, reports a zero-height viewport. Every budget
		 * fails against zero, so without this guard the header would flicker out of position on
		 * screens that can well afford it — and the observers would only correct it on the next
		 * resize.
		 */
		it('does not strip the header on a zero-height viewport it cannot yet measure', () => {
			setViewport(0);
			setBar(0);
			const node = headerNode(0);

			stickyHeader(node);

			expect(isSticky(node)).toBe(false);
		});
	});

	describe('reading the bar height', () => {
		/**
		 * The header mounts before the bar does — it is earlier in the DOM — so the first pass can
		 * find nothing published. Falling back to the layouts' own CSS default (`10rem`) rather
		 * than to zero keeps that first answer the conservative one: a header pinned for one frame
		 * on a screen with no room for it is the flash this guards against.
		 */
		it('falls back to the layouts’ own 10rem default before the bar has published', () => {
			setViewport(400); // budget 200px; 10rem at the 16px root is 160px, plus a 60px header
			setBar(null);
			const node = headerNode(60);

			stickyHeader(node);

			expect(isSticky(node)).toBe(false);
		});

		it('uses the published height in preference to that default once the bar reports', () => {
			setViewport(400);
			setBar(20);
			const node = headerNode(60);

			stickyHeader(node);

			expect(isSticky(node)).toBe(true);
		});

		it('reads a fractional published height rather than rounding it away', () => {
			setViewport(400);
			setBar(140.4); // 140.4 + 60 = 200.4, just over the 200px budget
			const node = headerNode(60);

			stickyHeader(node);

			expect(isSticky(node)).toBe(false);
		});

		/**
		 * The XL toggle (and 200% OS scale) moves the root font size before the bar has ever
		 * published — the same first-pass gap the previous two cases cover. The 10rem fallback
		 * must convert against *that* root size, not a baked-in 16px: at 16px it would read 160px
		 * (room to spare against a 250px budget); at the 32px this scale actually sets, the true
		 * 320px fallback is already over budget on its own. A hardcoded 16px here would pin the
		 * header into exactly the cramped, room-starved screen this feature exists to avoid.
		 */
		it('converts the 10rem default against the current root font size, not a fixed 16px', () => {
			document.documentElement.style.fontSize = '32px';
			setViewport(500); // budget 250px
			setBar(null);
			const node = headerNode(10);

			stickyHeader(node);

			expect(isSticky(node)).toBe(false);

			document.documentElement.style.removeProperty('font-size');
		});
	});

	describe('staying correct after first paint', () => {
		it('observes both the header and the document element', () => {
			setViewport(800);
			setBar(100);
			const node = headerNode(60);

			stickyHeader(node);

			expect(FakeResizeObserver.instances).toHaveLength(1);
			expect(FakeResizeObserver.instances[0].observed).toEqual([node, document.documentElement]);
		});

		it('watches the root style attribute, which is where --bottom-bar is written', () => {
			setViewport(800);
			setBar(100);

			stickyHeader(headerNode(60));

			expect(FakeMutationObserver.instances).toHaveLength(1);
			expect(FakeMutationObserver.instances[0].observed).toEqual([
				{ target: document.documentElement, options: { attributeFilter: ['style'] } }
			]);
		});

		it('gives up the pin when the header grows past the budget (the XL text toggle)', () => {
			setViewport(600);
			setBar(200);
			const node = headerNode(60);
			stickyHeader(node);
			expect(isSticky(node)).toBe(true);

			vi.spyOn(node, 'getBoundingClientRect').mockReturnValue({ height: 160 } as DOMRect);
			FakeResizeObserver.instances[0].fire();

			expect(isSticky(node)).toBe(false);
		});

		it('takes the pin back when the room returns', () => {
			setViewport(600);
			setBar(400);
			const node = headerNode(60);
			stickyHeader(node);
			expect(isSticky(node)).toBe(false);

			setBar(200);
			FakeResizeObserver.instances[0].fire();

			expect(isSticky(node)).toBe(true);
		});

		/**
		 * The bar grows after first paint more than once — the help footer arrives with its fetch,
		 * and the tabs rewrap at a large font scale. A custom property changing fires no event of
		 * any kind, so without the mutation watch the header would keep a pin the screen can no
		 * longer afford until something unrelated happened to resize it.
		 */
		it('re-decides when the bar republishes its height with no resize of its own', () => {
			setViewport(600);
			setBar(200);
			const node = headerNode(60);
			stickyHeader(node);
			expect(isSticky(node)).toBe(true);

			setBar(300); // the help footer landed
			FakeMutationObserver.instances[0].fire();

			expect(isSticky(node)).toBe(false);
		});
	});

	describe('teardown', () => {
		it('disconnects both observers and clears the attribute it set', () => {
			setViewport(800);
			setBar(100);
			const node = headerNode(60);
			const action = stickyHeader(node);
			expect(isSticky(node)).toBe(true);

			action.destroy();

			// Cleared, unlike `bottomBar.ts`'s deliberately-retained `--bottom-bar`: this attribute
			// lives on the node that is going away with it, so there is no shared state a sibling
			// shell's instance could inherit or have wiped out from under it.
			expect(node.hasAttribute('data-shell-header')).toBe(false);
			expect(FakeResizeObserver.instances[0].disconnected).toBe(true);
			expect(FakeMutationObserver.instances[0].disconnected).toBe(true);
		});

		it('is idempotent — calling destroy twice does not throw', () => {
			setViewport(800);
			setBar(100);
			const action = stickyHeader(headerNode(60));

			action.destroy();

			expect(() => action.destroy()).not.toThrow();
		});

		/**
		 * A Journaler-with-grants moves between the two shells (the Family tab, "back to your own
		 * journal"), so one instance's mount and the other's teardown can land in either order.
		 * Each acts only on its own node, so neither can disturb the other — the hazard
		 * `bottomBar.ts` has to reason carefully about does not exist here.
		 */
		it('never touches a sibling shell instance’s header', () => {
			setViewport(800);
			setBar(100);
			const outgoing = headerNode(60);
			const incoming = headerNode(60);
			stickyHeader(outgoing);
			const incomingAction = stickyHeader(incoming);

			incomingAction.destroy();

			expect(isSticky(outgoing)).toBe(true);
		});
	});
});
