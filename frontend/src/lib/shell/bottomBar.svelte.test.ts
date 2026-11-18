import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { reserveBottomBarSpace } from '#lib/shell/bottomBar.ts';

/**
 * `reserveBottomBarSpace` is a plain-DOM Svelte action (see bottomBar.ts) — nothing to mount, so
 * this exercises it directly against real jsdom elements. Still routed through the
 * `.svelte.test.ts`/`client` project (see vite.config.ts) because it touches `document` and
 * `ResizeObserver`, neither of which exist under the `server` project's node environment.
 *
 * The `client` project's own ResizeObserver polyfill (`components/test-setup.ts`) is a
 * permanent no-op by design — real measurement is a real-browser question Playwright owns. That
 * means it can never exercise the resize-driven half of this action, so this file installs its
 * own controllable stub for the duration of the suite and restores the shared one afterwards.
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
	/** Simulate the browser deciding the observed node's box changed. */
	fire(): void {
		this.callback([] as unknown as ResizeObserverEntry[], this);
	}
}

let realResizeObserver: typeof ResizeObserver;

beforeEach(() => {
	realResizeObserver = globalThis.ResizeObserver;
	FakeResizeObserver.instances = [];
	globalThis.ResizeObserver = FakeResizeObserver as unknown as typeof ResizeObserver;
});

afterEach(() => {
	globalThis.ResizeObserver = realResizeObserver;
	document.documentElement.style.removeProperty('--bottom-bar');
});

/** A bar `<div>` whose measured height is fixed by the test, as jsdom lays out nothing. */
function barNode(height: number): HTMLElement {
	const node = document.createElement('div');
	vi.spyOn(node, 'getBoundingClientRect').mockReturnValue({
		height,
		width: 320,
		top: 0,
		left: 0,
		right: 320,
		bottom: height,
		x: 0,
		y: 0,
		toJSON: () => ({})
	} as DOMRect);
	return node;
}

function publishedHeight(): string {
	return document.documentElement.style.getPropertyValue('--bottom-bar');
}

describe('reserveBottomBarSpace', () => {
	it('publishes the height synchronously on mount, before any resize fires', () => {
		reserveBottomBarSpace(barNode(64));

		expect(publishedHeight()).toBe('64px');
	});

	it('publishes 0px for a zero-height bar rather than leaving the property unset', () => {
		reserveBottomBarSpace(barNode(0));

		expect(publishedHeight()).toBe('0px');
	});

	it('preserves a fractional height exactly, since layout.css reads it as a literal length', () => {
		reserveBottomBarSpace(barNode(63.7));

		expect(publishedHeight()).toBe('63.7px');
	});

	it('publishes a two-row, large-scale bar height without truncation', () => {
		reserveBottomBarSpace(barNode(9999.5));

		expect(publishedHeight()).toBe('9999.5px');
	});

	it('observes exactly the node it was given', () => {
		const node = barNode(64);
		reserveBottomBarSpace(node);

		expect(FakeResizeObserver.instances).toHaveLength(1);
		expect(FakeResizeObserver.instances[0].observed).toEqual([node]);
	});

	it('re-publishes on a resize callback (font-scale change or help footer arriving late)', () => {
		const node = barNode(64);
		reserveBottomBarSpace(node);
		expect(publishedHeight()).toBe('64px');

		vi.spyOn(node, 'getBoundingClientRect').mockReturnValue({ height: 128 } as DOMRect);
		FakeResizeObserver.instances[0].fire();

		expect(publishedHeight()).toBe('128px');
	});

	it('the latest of several resize callbacks wins', () => {
		const node = barNode(64);
		reserveBottomBarSpace(node);
		const observer = FakeResizeObserver.instances[0];

		vi.spyOn(node, 'getBoundingClientRect').mockReturnValue({ height: 100 } as DOMRect);
		observer.fire();
		vi.spyOn(node, 'getBoundingClientRect').mockReturnValue({ height: 50 } as DOMRect);
		observer.fire();

		expect(publishedHeight()).toBe('50px');
	});

	it('destroy() disconnects the observer but leaves the published property in place', () => {
		const node = barNode(64);
		const action = reserveBottomBarSpace(node);
		expect(publishedHeight()).toBe('64px');

		action.destroy();

		// Deliberate, not an oversight — see the "second instance" test below for why clearing
		// it would be actively wrong. A stale value with no observer left to update it is still
		// only ever wrong for as long as nothing else mounts, and every mount republishes its
		// own height synchronously, before anything paints.
		expect(publishedHeight()).toBe('64px');
		expect(FakeResizeObserver.instances[0].disconnected).toBe(true);
	});

	it('destroy() is idempotent — calling it twice does not throw', () => {
		const action = reserveBottomBarSpace(barNode(64));

		action.destroy();

		expect(() => action.destroy()).not.toThrow();
	});

	it('destroy() before any resize callback has fired still leaves the initial publish', () => {
		const action = reserveBottomBarSpace(barNode(64));

		action.destroy();

		expect(publishedHeight()).toBe('64px');
	});

	/**
	 * Both app shells mount this action, and `--bottom-bar` is written to the single shared
	 * `document.documentElement` — so a Journaler-with-grants navigating between the two shells
	 * (the Family tab, "back to your own journal") can have one instance's mount and the other's
	 * teardown land in either order. `destroy()` deliberately does NOT clear the property (see
	 * `bottomBar.ts`'s own comment) for exactly this reason: if it did, whichever instance tore
	 * down *after* the other one mounted would wipe a reservation that was already correct,
	 * falling back to the CSS default (`10rem`) until something next resized the bar — on a
	 * tall, wrapped 200%-scale bar (finding #2 in docs/UX-AUDIT.md) that default under-reserves,
	 * quietly reopening the bug this action exists to fix.
	 */
	it('a second instance mounting then unmounting never clears a still-mounted first instance', () => {
		const first = reserveBottomBarSpace(barNode(180));
		expect(publishedHeight()).toBe('180px');

		const secondAction = reserveBottomBarSpace(barNode(64));
		expect(publishedHeight()).toBe('64px');

		secondAction.destroy();

		// The property is stale (still reads the second instance's last value, not the first's
		// true 180px) until the first instance's own observer next fires — but it is not wiped
		// to the under-reserving CSS default either, which is the failure mode that matters.
		expect(publishedHeight()).not.toBe('');

		first.destroy();
	});

	it('destroy() never touches unrelated inline styles on <html>', () => {
		document.documentElement.style.setProperty('--some-other-token', 'keep-me');
		const action = reserveBottomBarSpace(barNode(64));

		action.destroy();

		expect(document.documentElement.style.getPropertyValue('--some-other-token')).toBe('keep-me');
		document.documentElement.style.removeProperty('--some-other-token');
	});
});
