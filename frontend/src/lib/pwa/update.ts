import { engine } from '#lib/sync/engine.ts';

/**
 * Apply a waiting service-worker update, but only at a moment that cannot cost anyone a word.
 *
 * Two conditions, both required:
 *
 *  1. The outbox is empty. Activating drops the page's controller and can reload it; an
 *     unsynced op would survive in IndexedDB, but the in-memory editor state would not.
 *  2. The page is hidden. The writer has moved on — this is the same visibilitychange signal
 *     EntryEditor uses to flush, and the only reliable one on iOS.
 *
 * The result is an update that lands between sessions. There is deliberately no "a new
 * version is available, reload?" prompt: UX-PRINCIPLES §11 rules out modals that interrupt,
 * and an elder has no basis on which to answer that question anyway.
 */
export function watchForUpdates(): () => void {
	if (typeof navigator === 'undefined' || !('serviceWorker' in navigator)) return () => {};

	let waiting: ServiceWorker | null = null;
	/**
	 * Single-flight, because `engine.pending()` is awaited. Two visibility changes in quick
	 * succession would otherwise both pass the `waiting !== null` check before either cleared
	 * it, and the worker would be told to activate twice.
	 */
	let checking = false;

	async function maybeActivate(): Promise<void> {
		if (waiting === null || checking) return;
		if (document.visibilityState !== 'hidden') return;
		checking = true;
		try {
			if ((await engine.pending()) > 0) return;
			const target = waiting;
			if (target === null) return;
			waiting = null;
			target.postMessage('evertold:activate-update');
		} finally {
			checking = false;
		}
	}

	const onVisibility = () => void maybeActivate();
	document.addEventListener('visibilitychange', onVisibility);

	void navigator.serviceWorker.getRegistration().then((registration) => {
		if (registration === undefined) return;
		// A worker that finished installing before this page loaded is already waiting, and
		// will never fire `updatefound` again.
		if (registration.waiting !== null) {
			waiting = registration.waiting;
			void maybeActivate();
		}
		registration.addEventListener('updatefound', () => {
			const installing = registration.installing;
			if (installing === null) return;
			installing.addEventListener('statechange', () => {
				// A controller means this is an *update*, not the very first install — the
				// first worker has nothing to replace and activates on its own.
				if (installing.state === 'installed' && navigator.serviceWorker.controller !== null) {
					waiting = installing;
					void maybeActivate();
				}
			});
		});
	});

	return () => document.removeEventListener('visibilitychange', onVisibility);
}
