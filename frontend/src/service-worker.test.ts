import { beforeAll, beforeEach, describe, expect, it, onTestFinished, vi } from 'vitest';

/**
 * The service worker is exercised at the module boundary: fake `self`, `caches`, `location`,
 * and `fetch` globals stand in for the browser APIs, and the four `sw.addEventListener`
 * handlers registered at import time are driven with hand-rolled Extendable/Fetch/Message
 * events. `$app/manifest` (immutable/assets, base-relative `{ path }` entries) and `$app/env`
 * (version) are SvelteKit virtual modules, so they are mocked rather than resolved for real. The
 * mock paths carry no leading slash, exactly as a real build emits them, so the precache
 * assertions below prove the worker maps them back to the same root-relative URLs.
 *
 * Globals must be stubbed *before* the module is imported: `const sw = self as ...` captures
 * whatever `self` is at that instant, and the listeners are registered against it once.
 * `caches`, `location`, and `fetch`, by contrast, are read fresh inside the handlers on every
 * dispatch, so `beforeEach` re-stubs `caches`/`fetch` per test without needing to re-import.
 */

vi.mock('$app/manifest', () => ({
	immutable: [{ path: '_app/immutable/entry.js' }],
	assets: [{ path: 'favicon.svg' }, { path: 'icons/icon-192.png' }],
	prerendered: [],
	routes: []
}));
vi.mock('$app/env', () => ({
	version: 'test-version',
	dev: false,
	browser: true,
	building: false
}));

const BASE = 'https://evertold.example';
const CACHE_NAME = 'evertold-test-version';

class FakeExtendableEvent extends Event {
	private pending: Promise<unknown> = Promise.resolve();

	waitUntil(promise: Promise<unknown>): void {
		this.pending = promise;
	}

	settled(): Promise<unknown> {
		return this.pending;
	}
}

class FakeFetchEvent extends Event {
	private response: Promise<Response> | undefined;

	constructor(readonly request: Request) {
		super('fetch');
	}

	respondWith(response: Response | Promise<Response>): void {
		this.response = Promise.resolve(response);
	}

	awaitResponse(): Promise<Response> | undefined {
		return this.response;
	}
}

class FakeMessageEvent extends Event {
	constructor(readonly data: unknown) {
		super('message');
	}
}

/** A minimal Response stand-in: real `new Response()` always has `type: "default"`, never
 * "basic" — only the browser's fetch algorithm produces that, so the SW's caching condition
 * (`response.ok && response.type === 'basic'`) cannot be exercised with a real Response. */
function fakeResponse(
	body: string,
	init: { ok?: boolean; status?: number; type?: ResponseType } = {}
): Response {
	const { ok = true, status = ok ? 200 : 404, type = 'basic' } = init;
	const response = {
		ok,
		status,
		type,
		text: () => Promise.resolve(body),
		clone: () => fakeResponse(body, { ok, status, type })
	};
	return response as unknown as Response;
}

/** A minimal Request stand-in: the real `Request` constructor throws if asked for
 * `mode: "navigate"` (only the browser may produce a navigation request), so a duck-typed
 * object is used instead of `new Request(...)` everywhere in this file. */
function fakeRequest(url: string, init: { method?: string; mode?: string } = {}): Request {
	const { method = 'GET', mode = 'same-origin' } = init;
	const resolved = url.includes('://') ? url : new URL(url, BASE).toString();
	return { method, url: resolved, mode } as unknown as Request;
}

class FakeCache {
	private readonly store = new Map<string, Response>();
	readonly failing = new Set<string>();

	private key(input: Request | string): string {
		const url = typeof input === 'string' ? input : input.url;
		return url.includes('://') ? url : new URL(url, BASE).toString();
	}

	async addAll(urls: string[]): Promise<void> {
		for (const url of urls) {
			if (this.failing.has(url) || this.failing.has(this.key(url))) {
				throw new TypeError(`Failed to fetch ${url}`);
			}
			this.store.set(this.key(url), fakeResponse(`precached:${url}`));
		}
	}

	async match(input: Request | string): Promise<Response | undefined> {
		return this.store.get(this.key(input));
	}

	async put(input: Request | string, response: Response): Promise<void> {
		this.store.set(this.key(input), response);
	}

	has(input: string): boolean {
		return this.store.has(this.key(input));
	}

	get size(): number {
		return this.store.size;
	}
}

class FakeCacheStorage {
	private readonly named = new Map<string, FakeCache>();

	async open(name: string): Promise<FakeCache> {
		let cache = this.named.get(name);
		if (cache === undefined) {
			cache = new FakeCache();
			this.named.set(name, cache);
		}
		return cache;
	}

	async keys(): Promise<string[]> {
		return [...this.named.keys()];
	}

	async delete(name: string): Promise<boolean> {
		return this.named.delete(name);
	}

	get(name: string): FakeCache | undefined {
		return this.named.get(name);
	}
}

const claimMock = vi.fn().mockResolvedValue(undefined);
const skipWaitingMock = vi.fn().mockResolvedValue(undefined);
const fakeSelf = Object.assign(new EventTarget(), {
	clients: { claim: claimMock },
	skipWaiting: skipWaitingMock
});
const fetchMock = vi.fn();

let fakeCaches: FakeCacheStorage;

vi.stubGlobal('self', fakeSelf);
vi.stubGlobal('location', new URL(BASE));
vi.stubGlobal('fetch', fetchMock);
vi.stubGlobal('caches', new FakeCacheStorage());

await import('./service-worker');

function runLifecycleEvent(
	type: 'install' | 'activate',
	target: EventTarget = fakeSelf
): Promise<unknown> {
	const event = new FakeExtendableEvent(type);
	target.dispatchEvent(event);
	return event.settled();
}

async function fetchEvent(request: Request): Promise<Response | undefined> {
	const event = new FakeFetchEvent(request);
	fakeSelf.dispatchEvent(event);
	const response = event.awaitResponse();
	return response === undefined ? undefined : await response;
}

beforeEach(() => {
	fakeCaches = new FakeCacheStorage();
	vi.stubGlobal('caches', fakeCaches);
	fetchMock.mockReset();
	claimMock.mockClear();
	skipWaitingMock.mockClear();
	// Every test below except the 'dev mode' describe block exercises the production
	// (built-and-deployed) behaviour; Vitest's own default `import.meta.env.DEV` is `true`.
	import.meta.env.DEV = false;
});

describe('install', () => {
	it('precaches the shell, build output, and static files', async () => {
		await runLifecycleEvent('install');

		const cache = fakeCaches.get(CACHE_NAME);
		expect(cache).toBeDefined();
		expect(cache?.has('/')).toBe(true);
		expect(cache?.has('/_app/immutable/entry.js')).toBe(true);
		expect(cache?.has('/favicon.svg')).toBe(true);
		expect(cache?.has('/icons/icon-192.png')).toBe(true);
		expect(cache?.size).toBe(4);
	});

	it('hands addAll root-relative URLs with exactly one leading slash', async () => {
		// `$app/manifest` paths are base-relative; a missing `/` would resolve against the
		// worker's own URL, and a doubled one (`//_app/...`) is a protocol-relative URL to a
		// host named `_app` — either way install rejects or caches the wrong thing.
		const addAll = vi.spyOn(FakeCache.prototype, 'addAll');
		onTestFinished(() => addAll.mockRestore());

		await runLifecycleEvent('install');

		expect(addAll).toHaveBeenCalledOnce();
		const urls = addAll.mock.calls[0]?.[0] ?? [];
		expect(urls.filter((url) => !/^\/(?!\/)/.test(url))).toEqual([]);
	});

	it('fails the whole install if any single precache URL cannot be fetched', async () => {
		const cache = await fakeCaches.open(CACHE_NAME);
		cache.failing.add(new URL('/favicon.svg', BASE).toString());

		await expect(runLifecycleEvent('install')).rejects.toThrow();
	});
});

describe('activate', () => {
	it('deletes caches from older versions and claims open clients', async () => {
		await fakeCaches.open('evertold-old-version');
		await fakeCaches.open(CACHE_NAME);

		await runLifecycleEvent('activate');

		expect(await fakeCaches.keys()).toEqual([CACHE_NAME]);
		expect(claimMock).toHaveBeenCalledOnce();
	});

	it('claims clients on a first-ever activate with no stale caches to delete', async () => {
		await fakeCaches.open(CACHE_NAME);

		await runLifecycleEvent('activate');

		expect(await fakeCaches.keys()).toEqual([CACHE_NAME]);
		expect(claimMock).toHaveBeenCalledOnce();
	});
});

describe('fetch — method and origin gates', () => {
	it('leaves non-GET requests untouched, including /api/ POSTs', async () => {
		const response = await fetchEvent(fakeRequest('/api/sync/push', { method: 'POST' }));

		expect(response).toBeUndefined();
	});

	it('leaves HEAD requests untouched', async () => {
		const response = await fetchEvent(fakeRequest('/', { method: 'HEAD' }));

		expect(response).toBeUndefined();
	});

	it('leaves cross-origin GET requests untouched', async () => {
		const response = await fetchEvent(fakeRequest('https://other-origin.example/thing'));

		expect(response).toBeUndefined();
	});
});

describe('fetch — /api/ passthrough', () => {
	it('lets /api/* GET requests fall straight through, network-first with no fallback', async () => {
		const response = await fetchEvent(fakeRequest('/api/entries'));

		expect(response).toBeUndefined();
		expect(fetchMock).not.toHaveBeenCalled();
	});

	it('does not treat "/apifoo" as an API path (no trailing slash after "api")', async () => {
		fetchMock.mockResolvedValue(fakeResponse('not-api'));

		const response = await fetchEvent(fakeRequest('/apifoo'));

		expect(response).toBeDefined();
		await expect(response?.text()).resolves.toBe('not-api');
	});

	it('treats a double-slash "//api/" path as an API path, matching the backend guard', async () => {
		// `new URL(...).pathname` keeps the leading "//" literally, but FastAPI routes it to the
		// same endpoint — so a naive `startsWith('/api/')` would send it down the cache-first
		// branch and cache an API response. The SW normalizes the way `_is_api_path` does.
		fetchMock.mockResolvedValue(fakeResponse('{}'));
		const request = fakeRequest(`${BASE}//api/x`);
		expect(new URL(request.url).pathname).toBe('//api/x');

		const response = await fetchEvent(request);

		expect(response).toBeUndefined();
	});

	it('treats an upper-cased "/API/" path as an API path, matching the backend guard', async () => {
		fetchMock.mockResolvedValue(fakeResponse('{}'));

		const response = await fetchEvent(fakeRequest('/API/entries'));

		expect(response).toBeUndefined();
	});

	it('treats a bare "/api" with no trailing slash as an API path', async () => {
		fetchMock.mockResolvedValue(fakeResponse('{}'));

		const response = await fetchEvent(fakeRequest('/api'));

		expect(response).toBeUndefined();
	});

	it('does not cache attachment blobs', async () => {
		const response = await fetchEvent(fakeRequest('/api/attachments/abc123/blob'));

		expect(response).toBeUndefined();
	});
});

describe('fetch — cache-first for same-origin GETs', () => {
	it('serves a precached asset without hitting the network', async () => {
		const cache = await fakeCaches.open(CACHE_NAME);
		await cache.put(fakeRequest('/_app/immutable/entry.js'), fakeResponse('cached-js'));

		const response = await fetchEvent(fakeRequest('/_app/immutable/entry.js'));

		await expect(response?.text()).resolves.toBe('cached-js');
		expect(fetchMock).not.toHaveBeenCalled();
	});

	it('a query string on an otherwise-precached URL is a cache miss, not a match', async () => {
		const cache = await fakeCaches.open(CACHE_NAME);
		await cache.put(fakeRequest('/_app/immutable/entry.js'), fakeResponse('cached-js'));
		fetchMock.mockResolvedValue(fakeResponse('fresh-js'));

		const response = await fetchEvent(fakeRequest('/_app/immutable/entry.js?v=2'));

		await expect(response?.text()).resolves.toBe('fresh-js');
		expect(fetchMock).toHaveBeenCalledOnce();
	});

	it('caches a fresh ok+basic response on a cache miss and reuses it next time', async () => {
		fetchMock.mockResolvedValue(fakeResponse('fresh'));

		const first = await fetchEvent(fakeRequest('/never-precached.js'));
		await expect(first?.text()).resolves.toBe('fresh');
		expect(fetchMock).toHaveBeenCalledOnce();

		const second = await fetchEvent(fakeRequest('/never-precached.js'));
		await expect(second?.text()).resolves.toBe('fresh');
		expect(fetchMock).toHaveBeenCalledOnce();
	});

	it('does not cache a non-ok response, so the next request still hits the network', async () => {
		fetchMock.mockResolvedValue(fakeResponse('not found', { ok: false, status: 404 }));

		await fetchEvent(fakeRequest('/missing.js'));
		await fetchEvent(fakeRequest('/missing.js'));

		expect(fetchMock).toHaveBeenCalledTimes(2);
	});

	it('does not cache an ok response whose type is not "basic" (e.g. opaque)', async () => {
		fetchMock.mockResolvedValue(fakeResponse('opaque-body', { type: 'opaque' }));

		await fetchEvent(fakeRequest('/opaque.js'));
		await fetchEvent(fakeRequest('/opaque.js'));

		expect(fetchMock).toHaveBeenCalledTimes(2);
	});
});

describe('fetch — offline fallback', () => {
	it('serves the cached shell for an offline navigation that misses the cache', async () => {
		const cache = await fakeCaches.open(CACHE_NAME);
		await cache.put(fakeRequest('/'), fakeResponse('offline-shell'));
		fetchMock.mockRejectedValue(new TypeError('Failed to fetch'));

		const response = await fetchEvent(fakeRequest('/journal/deep-link', { mode: 'navigate' }));

		await expect(response?.text()).resolves.toBe('offline-shell');
	});

	it('does not fall back to the shell for a non-navigation request offline', async () => {
		const cache = await fakeCaches.open(CACHE_NAME);
		await cache.put(fakeRequest('/'), fakeResponse('offline-shell'));
		fetchMock.mockRejectedValue(new TypeError('Failed to fetch'));

		await expect(fetchEvent(fakeRequest('/some-asset.js'))).rejects.toThrow(
			'offline and not cached'
		);
	});

	it('throws when a navigation is offline and the shell itself was never precached', async () => {
		fetchMock.mockRejectedValue(new TypeError('Failed to fetch'));

		await expect(
			fetchEvent(fakeRequest('/journal/deep-link', { mode: 'navigate' }))
		).rejects.toThrow('offline and not cached');
	});
});

describe('dev mode — no interception', () => {
	// `$app/env`'s `version` is fixed for the life of one `vite dev` process (it only
	// changes on a fresh server start), so a worker that cached anything early in a dev session
	// would keep serving that snapshot indefinitely, out of step with whatever Vite's dev
	// server would otherwise have served for a since-edited module. The guard exists so dev
	// never caches or intercepts at all, and every request reaches the live dev server.

	it('does not precache anything on install', async () => {
		import.meta.env.DEV = true;

		await runLifecycleEvent('install');

		expect(await fakeCaches.keys()).toEqual([]);
	});

	it('does not delete stale caches or claim clients on activate', async () => {
		import.meta.env.DEV = true;
		await fakeCaches.open('evertold-old-version');

		await runLifecycleEvent('activate');

		expect(await fakeCaches.keys()).toEqual(['evertold-old-version']);
		expect(claimMock).not.toHaveBeenCalled();
	});

	it('leaves every fetch — including same-origin GETs — to the browser', async () => {
		import.meta.env.DEV = true;
		const cache = await fakeCaches.open(CACHE_NAME);
		await cache.put(fakeRequest('/src/lib/strings.ts'), fakeResponse('stale-strings'));

		const response = await fetchEvent(fakeRequest('/src/lib/strings.ts'));

		expect(response).toBeUndefined();
		expect(fetchMock).not.toHaveBeenCalled();
	});
});

describe('message — deferred activation', () => {
	it('ignores messages other than the activate-update sentinel', () => {
		fakeSelf.dispatchEvent(new FakeMessageEvent('some-other-message'));

		expect(skipWaitingMock).not.toHaveBeenCalled();
	});

	it('calls skipWaiting only for the activate-update sentinel', () => {
		fakeSelf.dispatchEvent(new FakeMessageEvent('evertold:activate-update'));

		expect(skipWaitingMock).toHaveBeenCalledOnce();
	});
});

describe('install — empty manifest', () => {
	// `immutable` is empty under `vite dev`, and nothing guarantees `static/` is non-empty; the
	// hand-added `'/'` must survive both, or the offline navigation fallback has nothing to
	// serve. A fresh copy of the worker is imported against its own `self`, so the listeners the
	// top-level import registered on `fakeSelf` do not also fire and pollute the cache.
	const emptySelf = Object.assign(new EventTarget(), {
		clients: { claim: claimMock },
		skipWaiting: skipWaitingMock
	});

	beforeAll(async () => {
		vi.resetModules();
		vi.doMock('$app/manifest', () => ({ immutable: [], assets: [], prerendered: [], routes: [] }));
		vi.stubGlobal('self', emptySelf);
		await import('./service-worker');
		vi.stubGlobal('self', fakeSelf);
	});

	it('precaches only the shell', async () => {
		const addAll = vi.spyOn(FakeCache.prototype, 'addAll');
		onTestFinished(() => addAll.mockRestore());

		await runLifecycleEvent('install', emptySelf);

		expect(addAll).toHaveBeenCalledExactlyOnceWith(['/']);
		expect(fakeCaches.get(CACHE_NAME)?.size).toBe(1);
	});
});
