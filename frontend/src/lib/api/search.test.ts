import { beforeEach, describe, expect, it, vi } from 'vitest';

// Mock the HTTP wrapper so these tests assert the exact path `searchEntries` builds, the same
// convention `entries.test.ts` uses. `vi.hoisted` makes the spy available to the hoisted
// `vi.mock` factory.
const { requestMock } = vi.hoisted(() => ({ requestMock: vi.fn() }));
vi.mock('#lib/api/client.ts', () => ({ request: requestMock }));

import { searchEntries } from '#lib/api/search.ts';

beforeEach(() => {
	requestMock.mockReset();
	requestMock.mockResolvedValue(undefined);
});

describe('searchEntries', () => {
	it('builds the query path for a plain word', async () => {
		await searchEntries('ruth');
		expect(requestMock).toHaveBeenCalledWith('/search?q=ruth', { fetchFn: undefined });
	});

	it('percent-encodes spaces and punctuation rather than sending them raw', async () => {
		await searchEntries('ruth & wedding?');
		expect(requestMock).toHaveBeenCalledWith('/search?q=ruth%20%26%20wedding%3F', {
			fetchFn: undefined
		});
	});

	it('encodes unicode and astral characters', async () => {
		await searchEntries('café 🎂');
		expect(requestMock).toHaveBeenCalledWith(`/search?q=${encodeURIComponent('café 🎂')}`, {
			fetchFn: undefined
		});
	});

	it('sends an empty query through rather than special-casing it — the caller decides that', async () => {
		await searchEntries('');
		expect(requestMock).toHaveBeenCalledWith('/search?q=', { fetchFn: undefined });
	});

	it('forwards a supplied fetchFn to request', async () => {
		const customFetch = vi.fn() as unknown as typeof fetch;
		await searchEntries('ruth', customFetch);
		expect(requestMock).toHaveBeenCalledWith('/search?q=ruth', { fetchFn: customFetch });
	});

	it('does not call request at all when the query cannot be encoded', () => {
		// `encodeURIComponent` throws a `URIError` on an unpaired surrogate rather than producing
		// a URL, and `searchEntries` is not `async`, so that throw happens synchronously — at
		// call time, not as a rejected promise. `runSearch` cannot hand it one (it clamps by code
		// point, so an emoji at the boundary is dropped whole rather than halved) and wraps the
		// call in `try/await` besides. Pinned so a future caller writing
		// `searchEntries(q).catch(fallback)` — where a synchronous throw escapes the `.catch()`
		// entirely — is a deliberate decision rather than a surprise.
		const unpairedHighSurrogate = 'a'.repeat(199) + '\uD83C';
		expect(() => searchEntries(unpairedHighSurrogate)).toThrow(URIError);
		expect(requestMock).not.toHaveBeenCalled();
	});
});
