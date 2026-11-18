import { describe, expect, it, vi } from 'vitest';
import { ApiError, request } from '#lib/api/client.ts';
import { strings } from '#lib/strings.ts';

function respondWith(status: number, body?: unknown, init: ResponseInit = {}): typeof fetch {
	return (async () =>
		new Response(body === undefined ? null : JSON.stringify(body), {
			status,
			headers: { 'content-type': 'application/json' },
			...init
		})) as unknown as typeof fetch;
}

describe('request — failures', () => {
	it('throws ApiError carrying the backend detail', async () => {
		const fetchFn = respondWith(400, { detail: 'nope' });

		await expect(request('/auth/login', { fetchFn })).rejects.toMatchObject({
			status: 400,
			detail: 'nope'
		});
	});

	it('exposes the whole failed body, which the claim page reads steward_name from', async () => {
		const fetchFn = respondWith(400, { steward_name: 'Sam' });

		const caught = await request('/auth/claim', { fetchFn }).catch((error) => error);

		expect(caught).toBeInstanceOf(ApiError);
		expect((caught as ApiError).body).toEqual({ steward_name: 'Sam' });
	});

	it('falls back to generic copy when the body has no detail', async () => {
		const fetchFn = respondWith(500);

		await expect(request('/auth/status', { fetchFn })).rejects.toMatchObject({
			status: 500,
			detail: strings.errors.generic
		});
	});

	it('falls back to generic copy when detail is present but empty', async () => {
		const fetchFn = respondWith(422, { detail: '' });

		await expect(request('/auth/status', { fetchFn })).rejects.toMatchObject({
			detail: strings.errors.generic
		});
	});

	it('falls back to generic copy when detail is not a string', async () => {
		const fetchFn = respondWith(422, { detail: [{ msg: 'too short' }] });

		await expect(request('/auth/status', { fetchFn })).rejects.toMatchObject({
			detail: strings.errors.generic
		});
	});

	it('turns a rejected fetch into an offline ApiError', async () => {
		const fetchFn = (async () => {
			throw new TypeError('Failed to fetch');
		}) as unknown as typeof fetch;

		await expect(request('/auth/status', { fetchFn })).rejects.toMatchObject({
			status: 0,
			detail: strings.errors.offline
		});
	});

	it('does not choke on an unparseable error body', async () => {
		const fetchFn = (async () =>
			new Response('<html>gateway</html>', { status: 502 })) as unknown as typeof fetch;

		await expect(request('/auth/status', { fetchFn })).rejects.toMatchObject({
			status: 502,
			detail: strings.errors.generic
		});
	});
});

describe('request — status boundaries', () => {
	it('treats a sub-200 status as a failure even though real fetch can never produce one', async () => {
		// `new Response(..., { status: 199 })` throws a RangeError in every fetch
		// implementation, so a real server can't reach this branch — but request() only
		// reads `.ok`/`.status`/`.json()`, so a duck-typed fake pins the defensive behaviour.
		const fetchFn = (async () =>
			({
				ok: false,
				status: 199,
				json: async () => ({})
			}) as unknown as Response) as unknown as typeof fetch;

		await expect(request('/auth/status', { fetchFn })).rejects.toMatchObject({
			status: 199,
			detail: strings.errors.generic
		});
	});

	it('treats 200 as success', async () => {
		const fetchFn = respondWith(200, { ok: true });

		await expect(request('/auth/status', { fetchFn })).resolves.toEqual({ ok: true });
	});

	it('treats 299 as success (Response.ok is 200-299 inclusive)', async () => {
		const fetchFn = respondWith(299, { ok: true });

		await expect(request('/auth/status', { fetchFn })).resolves.toEqual({ ok: true });
	});

	it('treats 300 as a failure', async () => {
		const fetchFn = respondWith(300, {});

		await expect(request('/auth/status', { fetchFn })).rejects.toMatchObject({
			status: 300,
			detail: strings.errors.generic
		});
	});
});

describe('request — non-JSON or empty success bodies', () => {
	it('resolves an empty 200 body as null rather than throwing on the JSON parse', async () => {
		const fetchFn = (async () => new Response('', { status: 200 })) as unknown as typeof fetch;

		await expect(request('/auth/status', { fetchFn })).resolves.toBeNull();
	});

	it('resolves a non-JSON 200 body as null', async () => {
		const fetchFn = (async () =>
			new Response('<html>ok</html>', { status: 200 })) as unknown as typeof fetch;

		await expect(request('/auth/status', { fetchFn })).resolves.toBeNull();
	});

	it('ignores a body on 204 even when the server sends one anyway', async () => {
		// A real `Response` can't be constructed this way — status 204 is a null-body
		// status and the constructor throws if given one. A misbehaving proxy could still
		// deliver this shape over the wire, so a duck-typed fake pins the defensive intent:
		// request() must never even attempt to parse a 204 body.
		const fetchFn = (async () =>
			({
				ok: true,
				status: 204,
				json: async () => {
					throw new Error('must not be called for a 204');
				}
			}) as unknown as Response) as unknown as typeof fetch;

		await expect(request('/auth/logout', { method: 'POST', fetchFn })).resolves.toBeUndefined();
	});
});

describe('request — detail extraction edge cases', () => {
	it('falls back to generic when detail is explicitly null, not merely absent', async () => {
		const fetchFn = respondWith(400, { detail: null });

		await expect(request('/auth/status', { fetchFn })).rejects.toMatchObject({
			detail: strings.errors.generic
		});
	});

	it('does not crash when the failed body is a bare JSON array', async () => {
		const fetchFn = respondWith(400, [1, 2, 3]);

		const caught = await request('/auth/status', { fetchFn }).catch((error) => error);

		expect(caught).toBeInstanceOf(ApiError);
		expect((caught as ApiError).detail).toBe(strings.errors.generic);
	});

	it('does not crash when the failed body is a bare JSON string', async () => {
		const fetchFn = respondWith(400, 'oops');

		await expect(request('/auth/status', { fetchFn })).rejects.toMatchObject({
			detail: strings.errors.generic
		});
	});

	it('does not crash when the failed body is a bare JSON number', async () => {
		const fetchFn = respondWith(400, 42);

		await expect(request('/auth/status', { fetchFn })).rejects.toMatchObject({
			detail: strings.errors.generic
		});
	});
});

describe('request — successes', () => {
	it('resolves 204 without parsing', async () => {
		const fetchFn = (async () => new Response(null, { status: 204 })) as unknown as typeof fetch;

		await expect(request('/auth/logout', { method: 'POST', fetchFn })).resolves.toBeUndefined();
	});

	it('parses a JSON body', async () => {
		const fetchFn = respondWith(200, { setup_complete: true, signed_in: false });

		await expect(request('/auth/status', { fetchFn })).resolves.toEqual({
			setup_complete: true,
			signed_in: false
		});
	});
});

describe('request — the call it actually makes', () => {
	it('prefixes /api, sends cookies, and omits a content-type when there is no body', async () => {
		const fetchFn = vi.fn(async () => new Response('{}', { status: 200 }));

		await request('/auth/status', { fetchFn: fetchFn as unknown as typeof fetch });

		expect(fetchFn).toHaveBeenCalledWith('/api/auth/status', {
			method: 'GET',
			credentials: 'same-origin',
			headers: undefined,
			body: undefined
		});
	});

	it('serialises a body and sets the content-type', async () => {
		const fetchFn = vi.fn(async () => new Response('{}', { status: 200 }));

		await request('/auth/login', {
			method: 'POST',
			body: { display_name: 'Sam' },
			fetchFn: fetchFn as unknown as typeof fetch
		});

		expect(fetchFn).toHaveBeenCalledWith('/api/auth/login', {
			method: 'POST',
			credentials: 'same-origin',
			headers: { 'content-type': 'application/json' },
			body: '{"display_name":"Sam"}'
		});
	});

	it('sends an explicit null body rather than treating it as absent', async () => {
		const fetchFn = vi.fn(async () => new Response('{}', { status: 200 }));

		await request('/auth/me', {
			method: 'PATCH',
			body: { email: null },
			fetchFn: fetchFn as unknown as typeof fetch
		});

		expect(fetchFn).toHaveBeenCalledWith(
			'/api/auth/me',
			expect.objectContaining({ body: '{"email":null}' })
		);
	});
});
