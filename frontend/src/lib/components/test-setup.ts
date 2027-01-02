// Setup for the `client` Vitest project (see vite.config.ts). Imported once per worker, before
// any spec, which is why the matchers and the teardown live here rather than in each file.
//
// jsdom ships no IndexedDB, and the elder-facing components mount straight onto the mirror
// (`FactForm` writes through `#lib/sync/facts.ts`), so their specs would fail at import time
// without one. Same reasoning as `src/lib/sync/test-setup.ts`: Dexie resolves the global when
// the module-level `new EvertoldDb()` runs, which is far too early for an import inside a spec.
import 'fake-indexeddb/auto';
import '@testing-library/jest-dom/vitest';
import { cleanup } from '@testing-library/svelte';
import { afterEach } from 'vitest';

// jsdom implements `<dialog>` markup but not `showModal()` / `close()`, and the app's two
// panels (`SettingsSheet`, `NotificationBell`) drive the native modal from a prop. Without
// these the effect throws out of band and the failure surfaces as an unhandled error rather
// than as an assertion. The focus trap and inertness are the browser's job — Playwright covers
// those — so this only has to move the `open` attribute and fire `close`.
if (typeof HTMLDialogElement !== 'undefined' && !HTMLDialogElement.prototype.showModal) {
	HTMLDialogElement.prototype.showModal = function showModal(this: HTMLDialogElement): void {
		this.open = true;
	};
	HTMLDialogElement.prototype.close = function close(this: HTMLDialogElement): void {
		this.open = false;
		this.dispatchEvent(new Event('close'));
	};
}

// jsdom has no layout, so it ships no `scrollIntoView` at all — and `HighlightedBody` calls it on
// the first `<mark>` whenever a reader arrives from a search. Without this the effect throws out
// of band and the failure surfaces as an unhandled error rather than as an assertion. Where the
// view actually lands is a real-browser question, so Playwright owns it; this only has to exist.
if (typeof Element !== 'undefined' && !Element.prototype.scrollIntoView) {
	Element.prototype.scrollIntoView = function scrollIntoView(): void {};
}

// jsdom has no layout engine, so it ships no `ResizeObserver` at all — and both app shells'
// `<div {@attach reserveBottomBarSpace}>` constructs one on mount to measure the fixed bottom bar.
// Without this the effect throws out of band and the failure surfaces as an unhandled error
// rather than as an assertion. Real measurement is a real-browser question Playwright already
// owns (`e2e/ux-rules.spec.ts`'s tab-bar-fit tests); this stub only has to exist and never fire,
// since jsdom never actually resizes anything for it to observe.
if (typeof ResizeObserver === 'undefined') {
	class NoopResizeObserver implements ResizeObserver {
		observe(): void {}
		unobserve(): void {}
		disconnect(): void {}
	}
	globalThis.ResizeObserver = NoopResizeObserver;
}

// Components mounted by one test would otherwise still be in the document for the next one, and
// `getByTestId` would throw on the duplicate rather than on the real defect.
afterEach(() => {
	cleanup();
});
