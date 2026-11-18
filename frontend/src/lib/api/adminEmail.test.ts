import { afterEach, describe, expect, it, vi } from 'vitest';
import {
	fetchEmailStatus,
	listEmailJobs,
	patchPersonContact,
	retryEmailJob,
	sendLinkByEmail
} from '#lib/api/adminEmail.ts';
import { ApiError } from '#lib/api/client.ts';

/**
 * Mirrors `api/admin.test.ts`: every wrapper here calls `request()` with no injectable
 * `fetchFn` except the GET ones, so stubbing the global `fetch` is the only way to see what
 * the POST/PATCH wrappers actually send. `request()` itself is exhaustively covered in
 * `api/client.test.ts`.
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

describe('api/adminEmail — each wrapper hits the right path, method, and body', () => {
	it('sendLinkByEmail POSTs the purpose', async () => {
		const spy = stubFetch(202, { queued: true, to: 'ray@example.com', link_state: 'active' });

		await sendLinkByEmail('p1', 'claim');

		expect(spy).toHaveBeenCalledWith(
			'/api/admin/people/p1/links/send',
			expect.objectContaining({ method: 'POST', body: JSON.stringify({ purpose: 'claim' }) })
		);
	});

	it('sendLinkByEmail resolves the queued result', async () => {
		stubFetch(202, { queued: true, to: 'ray@example.com', link_state: 'active' });

		await expect(sendLinkByEmail('p1', 'invite')).resolves.toEqual({
			queued: true,
			to: 'ray@example.com',
			link_state: 'active'
		});
	});

	it('listEmailJobs GETs /admin/email/jobs with no query by default', async () => {
		const spy = vi.fn(async () => new Response('[]', { status: 200 }));

		await listEmailJobs(undefined, spy as unknown as typeof fetch);

		expect(spy).toHaveBeenCalledWith(
			'/api/admin/email/jobs',
			expect.objectContaining({ method: 'GET' })
		);
	});

	it('listEmailJobs adds status_filter=dead for the dead-letter view', async () => {
		const spy = vi.fn(async () => new Response('[]', { status: 200 }));

		await listEmailJobs('dead', spy as unknown as typeof fetch);

		expect(spy).toHaveBeenCalledWith(
			'/api/admin/email/jobs?status_filter=dead',
			expect.objectContaining({ method: 'GET' })
		);
	});

	it('retryEmailJob POSTs to the job-specific retry path with no body', async () => {
		const spy = stubFetch(200, { id: 'j1' });

		await retryEmailJob('j1');

		expect(spy).toHaveBeenCalledWith(
			'/api/admin/email/jobs/j1/retry',
			expect.objectContaining({ method: 'POST', body: undefined })
		);
	});

	it('fetchEmailStatus GETs /admin/email/status', async () => {
		const spy = vi.fn(
			async () =>
				new Response(
					JSON.stringify({
						configured: true,
						dev_mailbox: false,
						pending: 0,
						dead: 0,
						sent_last_7_days: 0
					}),
					{ status: 200 }
				)
		);

		await fetchEmailStatus(spy as unknown as typeof fetch);

		expect(spy).toHaveBeenCalledWith(
			'/api/admin/email/status',
			expect.objectContaining({ method: 'GET' })
		);
	});

	it('patchPersonContact omits keys the caller did not supply', async () => {
		const spy = stubFetch();

		await patchPersonContact('p1', { nudge: false });

		expect(spy).toHaveBeenCalledWith(
			'/api/admin/people/p1/contact',
			expect.objectContaining({ method: 'PATCH', body: JSON.stringify({ nudge: false }) })
		);
	});

	it('patchPersonContact sends an explicit null to clear the address', async () => {
		const spy = stubFetch();

		await patchPersonContact('p1', { email: null });

		expect(spy).toHaveBeenCalledWith(
			'/api/admin/people/p1/contact',
			expect.objectContaining({ body: JSON.stringify({ email: null }) })
		);
	});

	it('propagates ApiError from a failing wrapper rather than swallowing it', async () => {
		stubFetch(404, { detail: 'Not found' });

		await expect(sendLinkByEmail('p1', 'claim')).rejects.toBeInstanceOf(ApiError);
	});
});
