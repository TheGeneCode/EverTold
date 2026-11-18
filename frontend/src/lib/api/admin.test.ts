import { afterEach, describe, expect, it, vi } from 'vitest';
import {
	createJournaler,
	createViewer,
	fetchRemovalImpact,
	grantJournal,
	issueLink,
	listAudiences,
	listDevices,
	listLinks,
	listPeople,
	listPersonGrants,
	qrUrl,
	removePerson,
	renameDevice,
	restorePerson,
	revokeDevice,
	revokeJournal
} from '#lib/api/admin.ts';
import { ApiError } from '#lib/api/client.ts';
import { strings } from '#lib/strings.ts';

/**
 * `listPeople`, `listLinks`, `listDevices`, and `listAudiences` take an injectable `fetchFn`;
 * every other wrapper calls `request()` with no override, so stubbing the global `fetch` is
 * the only way to see what they actually send (mirrors `api/auth.test.ts`).
 *
 * `request()` itself — ApiError mapping, malformed/empty bodies, 204 handling, status
 * boundaries — is already exhaustively covered in `api/client.test.ts`; these tests only
 * pin what each admin wrapper sends and where, so nothing here duplicates that suite.
 */
function stubFetch(status = 200, body: unknown = {}): ReturnType<typeof vi.fn> {
	const spy = vi.fn(
		async () => new Response(status === 204 ? null : JSON.stringify(body), { status })
	);
	vi.stubGlobal('fetch', spy);
	return spy;
}

afterEach(() => {
	vi.unstubAllGlobals();
});

describe('api/admin — each wrapper hits the right path, method, and body', () => {
	it('listPeople GETs /admin/people with no body', async () => {
		const spy = vi.fn(async () => new Response('[]', { status: 200 }));

		await listPeople(false, spy as unknown as typeof fetch);

		expect(spy).toHaveBeenCalledWith(
			'/api/admin/people',
			expect.objectContaining({ method: 'GET', body: undefined })
		);
	});

	it('listPeople resolves an empty array unchanged', async () => {
		const spy = vi.fn(async () => new Response('[]', { status: 200 }));

		await expect(listPeople(false, spy as unknown as typeof fetch)).resolves.toEqual([]);
	});

	it('listPeople(true) GETs /admin/people?include_removed=true', async () => {
		const spy = vi.fn(async () => new Response('[]', { status: 200 }));

		await listPeople(true, spy as unknown as typeof fetch);

		expect(spy).toHaveBeenCalledWith(
			'/api/admin/people?include_removed=true',
			expect.objectContaining({ method: 'GET' })
		);
	});

	it('createJournaler POSTs /admin/people/journaler with the given display_name', async () => {
		const spy = stubFetch();

		await createJournaler({ display_name: 'Grandma' });

		expect(spy).toHaveBeenCalledWith(
			'/api/admin/people/journaler',
			expect.objectContaining({
				method: 'POST',
				body: JSON.stringify({ display_name: 'Grandma' })
			})
		);
	});

	it('createJournaler includes the email key only when the caller supplies one', async () => {
		const spy = stubFetch();

		await createJournaler({ display_name: 'Grandma', email: 'g@example.com' });

		expect(spy).toHaveBeenCalledWith(
			'/api/admin/people/journaler',
			expect.objectContaining({
				body: JSON.stringify({ display_name: 'Grandma', email: 'g@example.com' })
			})
		);
	});

	it('createViewer POSTs journal_id and audience_ids, including an empty audience list', async () => {
		const spy = stubFetch();

		await createViewer({ display_name: 'Ray', journal_id: 'j1', audience_ids: [] });

		expect(spy).toHaveBeenCalledWith(
			'/api/admin/people/viewer',
			expect.objectContaining({
				method: 'POST',
				body: JSON.stringify({ display_name: 'Ray', journal_id: 'j1', audience_ids: [] })
			})
		);
	});

	it('listLinks GETs /admin/people/{id}/links', async () => {
		const spy = vi.fn(async () => new Response('[]', { status: 200 }));

		await listLinks('p1', spy as unknown as typeof fetch);

		expect(spy).toHaveBeenCalledWith(
			'/api/admin/people/p1/links',
			expect.objectContaining({ method: 'GET' })
		);
	});

	it('builds a degenerate double-slash path for an empty person id rather than guarding it', async () => {
		// Documents current behaviour: no wrapper validates personId before interpolating it,
		// so an empty id produces `/admin/people//links` and lets the backend 404 it.
		const spy = vi.fn(async () => new Response('[]', { status: 200 }));

		await listLinks('', spy as unknown as typeof fetch);

		expect(spy).toHaveBeenCalledWith('/api/admin/people//links', expect.anything());
	});

	it.each(['claim', 'invite'] as const)('issueLink POSTs {purpose: "%s"}', async (purpose) => {
		const spy = stubFetch();

		await issueLink('p1', purpose);

		expect(spy).toHaveBeenCalledWith(
			'/api/admin/people/p1/links',
			expect.objectContaining({ method: 'POST', body: JSON.stringify({ purpose }) })
		);
	});

	it('listDevices GETs /admin/people/{id}/devices', async () => {
		const spy = vi.fn(async () => new Response('[]', { status: 200 }));

		await listDevices('p1', spy as unknown as typeof fetch);

		expect(spy).toHaveBeenCalledWith(
			'/api/admin/people/p1/devices',
			expect.objectContaining({ method: 'GET' })
		);
	});

	it('revokeDevice DELETEs /admin/devices/{id} with no body and resolves the DeviceOut, is_current included', async () => {
		const spy = stubFetch(200, {
			id: 'd1',
			label: 'iPhone',
			created_at: '2026-07-01T00:00:00Z',
			last_seen_at: '2026-07-19T10:00:00Z',
			revoked_at: '2026-07-20T00:00:00Z',
			is_current: true
		});

		await expect(revokeDevice('d1')).resolves.toMatchObject({ id: 'd1', is_current: true });
		expect(spy).toHaveBeenCalledWith(
			'/api/admin/devices/d1',
			expect.objectContaining({ method: 'DELETE', body: undefined })
		);
	});

	it('renameDevice PATCHes /admin/devices/{id} with the new label', async () => {
		const spy = stubFetch(200, { id: 'd1', label: 'New label' });

		await renameDevice('d1', 'New label');

		expect(spy).toHaveBeenCalledWith(
			'/api/admin/devices/d1',
			expect.objectContaining({ method: 'PATCH', body: JSON.stringify({ label: 'New label' }) })
		);
	});

	it('listPersonGrants GETs /admin/people/{id}/grants with no body', async () => {
		const spy = vi.fn(async () => new Response('[]', { status: 200 }));

		await listPersonGrants('p1', spy as unknown as typeof fetch);

		expect(spy).toHaveBeenCalledWith(
			'/api/admin/people/p1/grants',
			expect.objectContaining({ method: 'GET', body: undefined })
		);
	});

	it('grantJournal POSTs { journal_id } to /admin/people/{id}/grants, with no audience_ids key', async () => {
		const spy = stubFetch(200, []);

		await grantJournal('p1', 'journal-9');

		expect(spy).toHaveBeenCalledWith(
			'/api/admin/people/p1/grants',
			expect.objectContaining({
				method: 'POST',
				body: JSON.stringify({ journal_id: 'journal-9' })
			})
		);
	});

	it('revokeJournal DELETEs /admin/people/{id}/grants/{journalId} with no body', async () => {
		const spy = stubFetch(200, []);

		await revokeJournal('p1', 'journal-9');

		expect(spy).toHaveBeenCalledWith(
			'/api/admin/people/p1/grants/journal-9',
			expect.objectContaining({ method: 'DELETE', body: undefined })
		);
	});

	it('fetchRemovalImpact GETs /admin/people/{id}/removal-impact with no body', async () => {
		const spy = vi.fn(async () => new Response('{}', { status: 200 }));

		await fetchRemovalImpact('p1', spy as unknown as typeof fetch);

		expect(spy).toHaveBeenCalledWith(
			'/api/admin/people/p1/removal-impact',
			expect.objectContaining({ method: 'GET', body: undefined })
		);
	});

	it('removePerson DELETEs /admin/people/{id} with no body and resolves the returned person', async () => {
		const spy = stubFetch(200, { id: 'p1', removed_at: '2026-08-20T00:00:00Z' });

		await expect(removePerson('p1')).resolves.toMatchObject({ removed_at: '2026-08-20T00:00:00Z' });
		expect(spy).toHaveBeenCalledWith(
			'/api/admin/people/p1',
			expect.objectContaining({ method: 'DELETE', body: undefined })
		);
	});

	it('restorePerson POSTs /admin/people/{id}/restore with no body and resolves the returned person', async () => {
		const spy = stubFetch(200, { id: 'p1', removed_at: null });

		await expect(restorePerson('p1')).resolves.toMatchObject({ removed_at: null });
		expect(spy).toHaveBeenCalledWith(
			'/api/admin/people/p1/restore',
			expect.objectContaining({ method: 'POST', body: undefined })
		);
	});

	it('listAudiences GETs /admin/journals/{id}/audiences', async () => {
		const spy = vi.fn(async () => new Response('[]', { status: 200 }));

		await listAudiences('j1', spy as unknown as typeof fetch);

		expect(spy).toHaveBeenCalledWith(
			'/api/admin/journals/j1/audiences',
			expect.objectContaining({ method: 'GET' })
		);
	});

	it('propagates ApiError from a failing wrapper rather than swallowing it', async () => {
		stubFetch(404, { detail: 'Not found' });

		await expect(createJournaler({ display_name: 'Grandma' })).rejects.toBeInstanceOf(ApiError);
	});
});

describe('qrUrl — the one wrapper that bypasses request()', () => {
	it('POSTs the url in the body — never the request line — with same-origin credentials', async () => {
		const spy = vi.fn(async () => new Response('<svg>ok</svg>', { status: 200 }));

		await qrUrl('https://example.com/join#tok', spy as unknown as typeof fetch);

		// A literal path with no query string and no fragment: the raw token travels only in
		// the POST body, never in anything that could land in an access log or a Referer.
		expect(spy).toHaveBeenCalledWith('/api/admin/links/qr', {
			method: 'POST',
			credentials: 'same-origin',
			headers: { 'content-type': 'application/json' },
			body: JSON.stringify({ url: 'https://example.com/join#tok' })
		});
	});

	it('wraps a successful SVG body as an encoded data: URI', async () => {
		const fetchFn = (async () =>
			new Response('<svg>ok</svg>', { status: 200 })) as unknown as typeof fetch;

		await expect(qrUrl('https://example.com/join#tok', fetchFn)).resolves.toBe(
			`data:image/svg+xml,${encodeURIComponent('<svg>ok</svg>')}`
		);
	});

	it('wraps an empty body as a bare data: URI rather than throwing', async () => {
		const fetchFn = (async () => new Response('', { status: 200 })) as unknown as typeof fetch;

		await expect(qrUrl('https://example.com/join#tok', fetchFn)).resolves.toBe(
			'data:image/svg+xml,'
		);
	});

	it.each([400, 404, 422, 500])(
		'fails as an ApiError carrying the status on a %i response',
		async (status) => {
			const fetchFn = (async () => new Response('', { status })) as unknown as typeof fetch;

			const caught = await qrUrl('https://example.com/join#tok', fetchFn).catch((e) => e);

			expect(caught).toBeInstanceOf(ApiError);
			expect((caught as ApiError).status).toBe(status);
		}
	);

	it('fails as an ApiError like every wrapper that goes through request()', async () => {
		// qrUrl hand-rolls its fetch because the response is SVG, not JSON — but it must still
		// surface one error type, so a caller branching on `instanceof ApiError` cannot
		// silently miss a QR failure.
		const fetchFn = (async () => new Response('', { status: 500 })) as unknown as typeof fetch;

		const caught = await qrUrl('https://example.com/join#tok', fetchFn).catch((e) => e);

		expect(caught).toBeInstanceOf(ApiError);
		expect((caught as ApiError).detail).toBe(strings.errors.generic);
	});

	it('turns a network rejection into the same offline ApiError request() produces', async () => {
		const fetchFn = (async () => {
			throw new TypeError('Failed to fetch');
		}) as unknown as typeof fetch;

		await expect(qrUrl('https://example.com/join#tok', fetchFn)).rejects.toMatchObject({
			status: 0,
			detail: strings.errors.offline
		});
	});
});
