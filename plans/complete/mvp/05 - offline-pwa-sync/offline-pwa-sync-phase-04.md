# Plan: Offline PWA & Sync — Phase 4: PWA shell & install guide

## Notes for future plans (from phase 3)

- **Only the boot gate may call `wipeMirror`, and only on an awaited answer.** Phase 3's
  post-boot `/` re-check was rewritten as `routeAfterClaim()` for exactly this: a
  fire-and-forget auth check that wipes on `signed_in: false` can land late, after the writer
  has moved on, and empty a mirror holding their entry. Any new background auth check must
  route only — never wipe.
- **A tombstone is "drop this id from the mirror", so it is a hard delete on the client.**
  The server's `pull` therefore defers wholly to `visible_entry_filter` and never adds its own
  `deleted_at` test: the Journaler's own trash arrives as an ordinary entry carrying
  `deleted_at`, and the mirror's `is_deleted` index is what separates trash from My Journal.
  Do not reintroduce a second trash check on either side.
- **Never `vi.useFakeTimers()` around code that touches the Dexie db.** `fake-indexeddb`
  resolves Dexie callbacks through real timers, so faking global time stalls every DB call and
  the test hangs, then bleeds into the next test's `afterEach`. Spy on
  `setTimeout`/`clearTimeout` call args instead.
- **`ownJournalId()` short-circuits on a remembered journal *id*, not on a remembered
  session**, so a Viewer (`journal_id: null`) re-asks the network every call and cannot answer
  offline. Harmless while no Viewer screen calls it; **phase 8 must give the Viewer case its
  own cached answer before wiring a screen through it.**
- **The engine is single-flight and its backoff is engine-wide, not per-op.** Anything new
  that wants to trigger sync should call `engine.syncNow()` and let it coalesce; do not add a
  second sync path.
- **e2e specs must not assert on `PATCH /api/entries/`** — journaler writes now reach the
  server as `POST /api/sync/push`. `e2e/journaler.ts:writeBody` waits on
  `strings.editor.savedShared` ("Shared ✓"), which proves the push landed, not just the
  autosave.

## Phase Context

Phase 4 of 5. Phases 1–3 shipped the server sync endpoints, the Dexie mirror + outbox, and a
mirror-first UI that already reads and writes with no connection — but only while the tab is
open. Reload offline today and the browser has no app shell to load.

This phase makes Evertold installable and the shell offline-durable: a web manifest and icons,
a SvelteKit-native service worker precaching the shell and going network-first for `/api`, an
update flow that never interrupts writing, `navigator.storage.persist()`, and a Steward-facing
"install this on their device" guide with the iOS Add-to-Home-Screen walkthrough that
RESEARCH §2 calls part of onboarding rather than a nice-to-have.

Run this after `offline-pwa-sync-phase-03.md` is complete and all its tests pass.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

See `strategy-offline-pwa-sync.md` for stack decisions and the architecture tree.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Precache manifest | `import { build, files, version } from '$service-worker'` — SvelteKit's built-in module; no plugin, no config |
| Shell HTML head | [frontend/src/app.html](frontend/src/app.html) — already has the `viewport-fit=cover` meta |
| Static asset root | [frontend/static/](frontend/static/) — currently holds only `robots.txt`; served at `/` |
| SPA fallback (already correct for a SW) | [backend/src/evertold/main.py](backend/src/evertold/main.py) `_spa_response` — real files win, everything else gets `index.html` |
| Copy | [frontend/src/lib/strings.ts](frontend/src/lib/strings.ts) — add an `install` block and `titles.install` |
| Admin nav to hang the guide off | [frontend/src/routes/admin/+layout.svelte](frontend/src/routes/admin/+layout.svelte), `strings.admin.navPeople` / `navGroups` |
| Analogous admin screen | [frontend/src/routes/admin/audiences/+page.svelte](frontend/src/routes/admin/audiences/+page.svelte) |
| Sync engine (for the update flow) | `import { engine } from '$lib/sync/engine'` — `pending()` |

## Approach

SvelteKit's native service worker is used rather than `@vite-pwa/sveltekit`: the project is on
Vite 8, and the plugin's docs still route newer Vite APIs through preview builds. `$service-worker`
already supplies the exact precache manifest (`build`, `files`, `version`), and SvelteKit
registers `src/service-worker.ts` automatically at build time — so the plugin's remaining value
is manifest generation, which is a 30-line JSON file we want to control anyway.

Caching is two rules and no more. The app shell and hashed build assets are precached and served
cache-first (they are content-hashed, so staleness is impossible). `/api/*` is network-first with
**no cache fallback at all** — the Dexie mirror is the offline data store, and a second stale copy
of API responses would be a competing source of truth the sync protocol knows nothing about.

The update flow is the elder-first constraint. A new service worker never calls `skipWaiting()`
on its own: `clients.claim()` mid-sentence can reload the page under someone's hands. Instead the
waiting worker sits until the outbox is empty *and* the page is hidden, then activates — so the
update lands between sessions, invisibly, which is what "never interrupts writing" actually
requires.

## Implementation Steps

### Step 1 — Icons
**Model:** haiku — mechanical asset generation, verified by the manifest lint in the browser.

Create `frontend/static/icons/` with four PNGs derived from the existing
`frontend/src/lib/assets/favicon.svg`:

| File | Size | Notes |
|---|---|---|
| `icon-192.png` | 192×192 | `purpose: any` |
| `icon-512.png` | 512×512 | `purpose: any` |
| `icon-512-maskable.png` | 512×512 | `purpose: maskable` — artwork inset to the middle 80% so Android's adaptive-icon mask cannot clip it |
| `apple-touch-icon.png` | 180×180 | iOS ignores the manifest's icons for Home Screen; **this file is what an iPhone actually uses**, and without it iOS screenshots the page |

Generate with whatever is available (`npx sharp-cli`, ImageMagick, or an inline Node script
using `sharp`). Opaque background — iOS composites no transparency and a transparent icon comes
out black.

### Step 2 — Web manifest
**Model:** sonnet — small, fully specified, but the field values decide whether the app installs at all.

Create `frontend/static/manifest.webmanifest`:

```json
{
	"name": "Evertold",
	"short_name": "Evertold",
	"description": "Your family's stories, kept safe.",
	"start_url": "/",
	"scope": "/",
	"display": "standalone",
	"orientation": "portrait",
	"background_color": "#ffffff",
	"theme_color": "#171717",
	"lang": "en",
	"icons": [
		{ "src": "/icons/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any" },
		{ "src": "/icons/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any" },
		{
			"src": "/icons/icon-512-maskable.png",
			"sizes": "512x512",
			"type": "image/png",
			"purpose": "maskable"
		}
	]
}
```

`display: standalone` is what removes Safari's chrome and gives a Home-Screen launch its own
storage counter (RESEARCH §2) — the reason installation matters for durability, not just for
looks. `theme_color` matches the existing `bg-neutral-900` primary button.

### Step 3 — Shell head tags
**Model:** haiku — four static lines; the browser's install prompt is the verifier.

Add to `<head>` in `frontend/src/app.html`, before `%sveltekit.head%`:

```html
		<link rel="manifest" href="/manifest.webmanifest" />
		<meta name="theme-color" content="#171717" />
		<!-- iOS ignores the manifest for the Home Screen icon and uses this instead; without
			 it an installed app gets a screenshot of the page as its icon. -->
		<link rel="apple-touch-icon" href="/icons/apple-touch-icon.png" />
		<meta name="apple-mobile-web-app-capable" content="yes" />
		<meta name="apple-mobile-web-app-title" content="Evertold" />
```

### Step 4 — Service worker
**Model:** opus — a wrong cache rule serves stale code or, worse, stale memories, and a bad SW is sticky on the device.

Create `frontend/src/service-worker.ts`. SvelteKit registers this automatically; no config change.

```ts
/// <reference types="@sveltejs/kit" />
/// <reference lib="webworker" />

import { build, files, version } from '$service-worker';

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
const PRECACHE = [...build, ...files];

sw.addEventListener('install', (event) => {
	event.waitUntil(
		caches.open(CACHE).then((cache) => cache.addAll(PRECACHE))
		// No skipWaiting() here on purpose — see the 'message' handler below.
	);
});

sw.addEventListener('activate', (event) => {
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
	const request = event.request;
	// Only GET is cacheable, and only our own origin. Sync push/pull are POSTs and fall
	// through to the network untouched.
	if (request.method !== 'GET') return;

	const url = new URL(request.url);
	if (url.origin !== location.origin) return;

	if (url.pathname.startsWith('/api/')) {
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
```

Add `"types": ["@sveltejs/kit"]` handling if `npm run check` complains about
`$service-worker` — SvelteKit's generated `.svelte-kit/tsconfig.json` already includes it, so
this should need no change.

### Step 5 — Persistence request and the safe update flow
**Model:** opus — the "never interrupt writing" rule lives here, and it is the elder-first invariant this phase exists to honour.

Create `frontend/src/lib/pwa/storage.ts`:

```ts
/**
 * Ask the browser to exempt our data from eviction.
 *
 * RESEARCH §2: iOS evicts script-writable storage after 7 days of not visiting, and a
 * Home-Screen web app gets a separate, far more durable counter. The mirror is disposable
 * either way (it re-pulls from cursor 0), but the OUTBOX is not — it holds writes the server
 * has never seen, and losing it would lose a memory. That is what this is protecting.
 *
 * Best-effort by design: Safari grants it silently on installed apps and refuses elsewhere,
 * and there is nothing useful to tell an 80-year-old about the outcome. Never surfaced.
 */
export async function requestPersistence(): Promise<boolean> {
	try {
		if (typeof navigator === 'undefined' || navigator.storage?.persist === undefined) {
			return false;
		}
		if (await navigator.storage.persisted()) return true;
		return await navigator.storage.persist();
	} catch {
		return false;
	}
}
```

Create `frontend/src/lib/pwa/update.ts`:

```ts
import { engine } from '$lib/sync/engine';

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

	async function maybeActivate(): Promise<void> {
		if (waiting === null) return;
		if (document.visibilityState !== 'hidden') return;
		if ((await engine.pending()) > 0) return;
		waiting.postMessage('evertold:activate-update');
		waiting = null;
	}

	const onVisibility = () => void maybeActivate();
	document.addEventListener('visibilitychange', onVisibility);

	void navigator.serviceWorker.getRegistration().then((registration) => {
		if (registration === undefined) return;
		if (registration.waiting !== null) waiting = registration.waiting;
		registration.addEventListener('updatefound', () => {
			const installing = registration.installing;
			if (installing === null) return;
			installing.addEventListener('statechange', () => {
				if (installing.state === 'installed' && navigator.serviceWorker.controller !== null) {
					waiting = installing;
					void maybeActivate();
				}
			});
		});
	});

	return () => document.removeEventListener('visibilitychange', onVisibility);
}
```

Wire both into `frontend/src/routes/+layout.svelte`, in the same `$effect` that starts the sync
engine (phase 3, step 6):

```ts
	$effect(() => {
		if (!ready) return;
		void requestPersistence();
		const stopEngine = engine.start();
		const stopUpdates = watchForUpdates();
		return () => {
			stopEngine();
			stopUpdates();
		};
	});
```

### Step 6 — Install-guide copy
**Model:** haiku — pure string authoring against a specified structure.

Add to `frontend/src/lib/strings.ts`: `titles.install: 'Put it on their phone — Evertold'`,
`admin.navInstall: 'Put it on their phone'`, and an `install` block. The audience is the
**Steward**, standing next to the elder, so the copy is instructions to give — not to follow:

```ts
	install: {
		title: 'Put Evertold on their phone',
		intro:
			"Do this once, on their device, while you're with them. It puts Evertold on their home screen like any other app — so they tap a picture, not a web address — and it lets Evertold keep their stories safe on the phone even with no signal.",
		whyHeading: 'Why it matters',
		whyBody:
			"Opened from the home screen, Evertold keeps their writing on the phone far more reliably, and it works with no connection at all. Opened from a web browser, the phone may clear it out after a week of not being used.",
		iosHeading: 'On an iPhone or iPad',
		iosSteps: [
			'Open their link in Safari. It has to be Safari — Chrome on an iPhone cannot do this.',
			'Tap the Share button at the bottom of the screen: a square with an arrow pointing up.',
			'Scroll down the list and tap "Add to Home Screen".',
			'Tap "Add" in the top corner.',
			'Close Safari. Find the Evertold icon on their home screen and open it from there from now on.'
		],
		androidHeading: 'On an Android phone',
		androidSteps: [
			'Open their link in Chrome.',
			'Tap the three dots in the top corner.',
			'Tap "Install app" or "Add to Home screen", then confirm.',
			'Close Chrome and open Evertold from the new icon.'
		],
		desktopHeading: 'On a computer',
		desktopSteps: [
			'Open Evertold in Chrome or Edge.',
			'Click the install icon at the right-hand end of the address bar.',
			'Click "Install".'
		],
		checkHeading: 'How to check it worked',
		checkBody:
			'Open it from the new icon. If there is no address bar across the top, it is installed properly.',
		installNow: 'Install it on this device',
		installed: 'Evertold is installed on this device.'
	},
```

### Step 7 — Steward install guide page
**Model:** sonnet — a static content screen modeled on `admin/audiences/+page.svelte`.

Create `frontend/src/routes/admin/install/+page.svelte`: an `<h1>` of `strings.install.title`,
the intro, and each platform as an `<h2>` + ordered list rendered from the `*Steps` arrays.
Give the page `data-testid="install-guide"` and each list `data-testid="install-steps-ios"` /
`-android` / `-desktop`.

Include a progressive-enhancement install button that only appears where the browser offers one
(Chrome/Edge; never on iOS, which has no such API — hence the walkthrough):

```svelte
	let deferred = $state<BeforeInstallPromptEvent | null>(null);
	let installed = $state(false);

	onMount(() => {
		// Chromium fires this instead of showing its own bar; iOS Safari never does, which
		// is exactly why the written walkthrough above is the primary path, not a fallback.
		const onPrompt = (event: Event) => {
			event.preventDefault();
			deferred = event as BeforeInstallPromptEvent;
		};
		window.addEventListener('beforeinstallprompt', onPrompt);
		installed = window.matchMedia('(display-mode: standalone)').matches;
		return () => window.removeEventListener('beforeinstallprompt', onPrompt);
	});
```

Declare `BeforeInstallPromptEvent` in `frontend/src/app.d.ts` (`interface BeforeInstallPromptEvent
extends Event { prompt(): Promise<void>; userChoice: Promise<{ outcome: 'accepted' | 'dismissed' }> }`)
— it is not in the standard DOM lib.

Add a nav link to `frontend/src/routes/admin/+layout.svelte` alongside People and Groups, using
`strings.admin.navInstall` and `data-testid="nav-install"`.

### Step 8 — Tests
**Model:** haiku — fully specified by the Tests table.

Unit: `frontend/src/lib/pwa/storage.test.ts` and `frontend/src/lib/pwa/update.test.ts` (these
live outside `src/lib/sync/`, so they land in the existing `server` Vitest project — stub
`navigator.storage` and `document.visibilityState` directly).

E2E: extend `frontend/e2e/` with `pwa.spec.ts`.

## Tests

| Test name | Setup | Expected result |
|---|---|---|
| `storage: requests persistence when not yet granted` | `navigator.storage.persisted()` → false, `persist()` → true | Returns true; `persist` called once |
| `storage: does not re-request when already persisted` | `persisted()` → true | Returns true; `persist` **not** called |
| `storage: returns false when the API is absent` | `navigator.storage` undefined | Returns false, does not throw |
| `storage: returns false when persist throws` | `persist()` rejects | Returns false, does not throw |
| `update: does not activate while the page is visible` | Waiting worker, `visibilityState: 'visible'`, empty outbox | `postMessage` not called |
| `update: does not activate while the outbox has ops` | Waiting worker, hidden, `engine.pending()` → 2 | `postMessage` not called |
| `update: activates when hidden and fully synced` | Waiting worker, hidden, `pending()` → 0 | `postMessage('evertold:activate-update')` called once |
| `update: activates only once` | Same setup, fire `visibilitychange` twice | `postMessage` called once |
| `update: is a no-op without serviceWorker support` | `navigator.serviceWorker` absent | Returns a disposer, does not throw |
| `pwa e2e: the manifest is served and well-formed` | `request.get('/manifest.webmanifest')` | 200; `name` == "Evertold"; `display` == "standalone"; 3 icons |
| `pwa e2e: every manifest icon and the apple-touch-icon resolve` | GET each `icons[].src` plus `/icons/apple-touch-icon.png` | All 200 with an `image/png` content-type |
| `pwa e2e: the shell links the manifest and the apple touch icon` | Load `/` | `link[rel=manifest]` and `link[rel=apple-touch-icon]` both present |
| `pwa e2e: the service worker registers and controls the page` | Load `/`, wait for `navigator.serviceWorker.ready` | Resolves; `navigator.serviceWorker.controller` is non-null after one reload |
| `pwa e2e: the steward guide lists the iOS steps` | Sign in as Steward, click `nav-install` | `install-guide` visible; `install-steps-ios` has 5 `<li>` |
| `pwa e2e: the guide passes the axe sweep` | Same page | No violations (match `e2e/a11y.spec.ts`'s existing pattern) |

The service-worker e2e specs must run in the **desktop-chromium** project only — WebKit under
Playwright does not register service workers reliably. Guard with
`test.skip(({ browserName }) => browserName !== 'chromium', 'service workers need Chromium')`
and say why in the skip message.

## Verification

```sh
cd frontend && npm run test:unit -- --run
cd frontend && npm run lint && npm run check
cd frontend && npm run build
cd frontend && npx playwright test
cd backend && uv run pytest -x -q     # test_spa_serving must still pass: /manifest.webmanifest
                                      # and /icons/* are real files and must not get the shell
```

Manual smoke — this phase is only truly verified on a device:

1. `just serve-prod`, open in Chrome, DevTools → Application → Manifest: no errors, icons render.
2. Application → Service Workers: one worker, activated. Check "Offline", reload — **the shell
   still paints** and My Journal renders from the mirror.
3. Install via the address-bar icon; it launches with no address bar.
4. On an iPhone over the LAN: follow `/admin/install` step by step, confirm the Home Screen icon
   is the Evertold artwork (not a screenshot) and the launch is chromeless.
5. Rebuild the frontend while the editor is open and focused → confirm nothing reloads mid-typing;
   background the app, return, and confirm the new version is live.
