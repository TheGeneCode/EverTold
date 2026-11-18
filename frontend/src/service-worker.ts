/// <reference types="@sveltejs/kit" />
/// <reference lib="webworker" />

import { version } from '$app/env';
import { assets, immutable } from '$app/manifest';

/**
 * The app shell, cached so an installed Evertold opens instantly and works with no network.
 *
 * Two rules, deliberately:
 *
 *  1. Build output and static files are content-hashed by Vite, so they are cached under a
 *     version-scoped cache name and served cache-first. Staleness is impossible.
 *  2. `/api/*` is network-first with NO cache fallback. The Dexie mirror is the offline data
 *     store (docs/ARCHITECTURE.md: "the server database is the source of truth; client
 *     mirrors are disposable caches"). A second cached copy of API responses would be a
 *     competing source of truth the sync protocol knows nothing about, and it could serve a
 *     Journaler an entry the server had already tombstoned.
 */

const sw = self as unknown as ServiceWorkerGlobalScope;

const CACHE = `evertold-${version}`;
/**
 * `$app/manifest` paths are relative to `paths.base`, which this app never sets (see the
 * `sveltekit()` options in `vite.config.ts`), so the root-relative URL is just `/` + path.
 * `prerendered` is deliberately absent: nothing is prerendered (`+layout.ts` sets
 * `prerender = false`).
 */
const rootRelative = ({ path }: { path: string }): string => `/${path}`;

/**
 * `'/'` is added by hand: this is an SPA with `fallback: 'index.html'` and nothing
 * prerendered, so the shell HTML appears in neither `immutable` nor `assets` — and without it
 * here the offline navigation fallback below would have nothing to serve.
 */
const PRECACHE = ['/', ...immutable.map(rootRelative), ...assets.map(rootRelative)];

sw.addEventListener('install', (event) => {
	// `vite dev` never bumps `version` (see below), so a worker installed early in a dev
	// session keeps the same cache name for as long as that server runs — every edit after
	// that first install would otherwise be cached over, and Vite's own dev server, which
	// already serves each module fresh on every request, would silently lose that race.
	if (import.meta.env.DEV) return;
	event.waitUntil(
		caches.open(CACHE).then((cache) => cache.addAll(PRECACHE))
		// No skipWaiting() here on purpose — see the 'message' handler below.
	);
});

sw.addEventListener('activate', (event) => {
	if (import.meta.env.DEV) return;
	event.waitUntil(
		(async () => {
			for (const key of await caches.keys()) {
				if (key !== CACHE) await caches.delete(key);
			}
			await sw.clients.claim();
		})()
	);
});

sw.addEventListener('fetch', (event) => {
	// Same reasoning as 'install': in dev, `version` never changes between edits, so
	// cache-first here would keep answering with whatever a module looked like the moment it
	// was first requested this session, regardless of what the developer has since changed on
	// disk — until an unrelated module fetched fresh expects a shape the stale one no longer
	// provides. Left unguarded, that is exactly what produced a `TypeError: Cannot read
	// properties of undefined (reading 'call')` on `/join` mid-session: `/join` shares kit
	// runtime chunks with every other route, some cached from before that session's edits, some
	// fetched fresh after them.
	if (import.meta.env.DEV) return;
	const request = event.request;
	// Only GET is cacheable, and only our own origin. Sync push/pull are POSTs and fall
	// through to the network untouched.
	if (request.method !== 'GET') return;

	const url = new URL(request.url);
	if (url.origin !== location.origin) return;

	// Matched the way the backend's `_is_api_path` matches: leading slashes collapsed and
	// case-folded. `//api/x` and `/API/x` reach the same FastAPI route, so if this check
	// disagreed they would take the cache-first branch and a cached API response would become
	// exactly the competing source of truth the no-fallback rule exists to prevent.
	const path = url.pathname.replace(/^\/+/, '').toLowerCase();
	if (path === 'api' || path.startsWith('api/')) {
		// Network-first, no fallback: a failure here surfaces as ApiError(status 0), which is
		// exactly the signal the sync engine and the boot gate already treat as "offline".
		return;
	}

	event.respondWith(
		(async () => {
			const cache = await caches.open(CACHE);

			const cached = await cache.match(request);
			if (cached !== undefined) return cached;

			try {
				const response = await fetch(request);
				if (response.ok && response.type === 'basic') {
					await cache.put(request, response.clone());
				}
				return response;
			} catch {
				// A navigation that misses the cache is a deep link into the SPA. The backend
				// answers every unknown path with index.html (main.py:_spa_response), and the
				// client router takes it from there — so serving the cached shell is exactly
				// what the server would have said.
				if (request.mode === 'navigate') {
					const shell = await cache.match('/');
					if (shell !== undefined) return shell;
				}
				throw new Error('offline and not cached');
			}
		})()
	);
});

/**
 * Activate on request only.
 *
 * `skipWaiting()` in `install` would swap the controlling worker while someone is mid-
 * sentence, and a claimed client can reload under their hands. UX-PRINCIPLES §11 forbids
 * anything that interrupts writing, so the page decides when it is safe (see
 * `lib/pwa/update.ts`) and tells us.
 */
sw.addEventListener('message', (event) => {
	if (event.data === 'evertold:activate-update') void sw.skipWaiting();
});
