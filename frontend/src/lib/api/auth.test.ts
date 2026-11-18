import { afterEach, describe, expect, it, vi } from 'vitest';
import {
	bootstrap,
	claim,
	fetchAuthStatus,
	forgotPassword,
	login,
	logout,
	resetPassword,
	saveMyEmail
} from '#lib/api/auth.ts';

/**
 * Only `fetchAuthStatus` takes an injectable `fetchFn`; every other wrapper calls
 * `request()` with no override, so it always resolves the module-level global `fetch`.
 * Stubbing that global is the only way to see what these wrappers actually send.
 */
function stubFetch(status = 200): ReturnType<typeof vi.fn> {
	const spy = vi.fn(async () => new Response(status === 204 ? null : '{}', { status }));
	vi.stubGlobal('fetch', spy);
	return spy;
}

afterEach(() => {
	vi.unstubAllGlobals();
});

describe('api/auth — each wrapper hits the right path, method, and body', () => {
	it('fetchAuthStatus GETs /auth/status with no body', async () => {
		const spy = vi.fn(async () => new Response('{}', { status: 200 }));

		await fetchAuthStatus(spy as unknown as typeof fetch);

		expect(spy).toHaveBeenCalledWith(
			'/api/auth/status',
			expect.objectContaining({ method: 'GET', body: undefined })
		);
	});

	it('login POSTs /auth/login with display_name and password', async () => {
		const spy = stubFetch();

		await login({ display_name: 'Sam', password: 'correct-horse-battery' });

		expect(spy).toHaveBeenCalledWith(
			'/api/auth/login',
			expect.objectContaining({
				method: 'POST',
				body: JSON.stringify({ display_name: 'Sam', password: 'correct-horse-battery' })
			})
		);
	});

	it('logout POSTs /auth/logout with no body and resolves undefined on 204', async () => {
		const spy = stubFetch(204);

		await expect(logout()).resolves.toBeUndefined();
		expect(spy).toHaveBeenCalledWith(
			'/api/auth/logout',
			expect.objectContaining({ method: 'POST', body: undefined })
		);
	});

	it('claim POSTs /auth/claim with the token wrapped in {token}', async () => {
		const spy = stubFetch();

		await claim('a-raw-token');

		expect(spy).toHaveBeenCalledWith(
			'/api/auth/claim',
			expect.objectContaining({ method: 'POST', body: JSON.stringify({ token: 'a-raw-token' }) })
		);
	});

	it('forgotPassword POSTs /auth/forgot with display_name', async () => {
		const spy = stubFetch(204);

		await forgotPassword('Sam');

		expect(spy).toHaveBeenCalledWith(
			'/api/auth/forgot',
			expect.objectContaining({ method: 'POST', body: JSON.stringify({ display_name: 'Sam' }) })
		);
	});

	it('resetPassword POSTs /auth/reset with token and password', async () => {
		const spy = stubFetch();

		await resetPassword({ token: 'a-reset-token', password: 'correct-horse-battery' });

		expect(spy).toHaveBeenCalledWith(
			'/api/auth/reset',
			expect.objectContaining({
				method: 'POST',
				body: JSON.stringify({ token: 'a-reset-token', password: 'correct-horse-battery' })
			})
		);
	});
});

describe('bootstrap — email is omitted vs sent, never defaulted to null', () => {
	it('omits the email key entirely when the caller does not supply one', async () => {
		const spy = stubFetch();

		await bootstrap({
			setup_code: 'ABCD-EFGH-JKMN',
			display_name: 'Sam',
			password: 'correct-horse-battery'
		});

		expect(spy).toHaveBeenCalledWith(
			'/api/auth/bootstrap',
			expect.objectContaining({
				body: JSON.stringify({
					setup_code: 'ABCD-EFGH-JKMN',
					display_name: 'Sam',
					password: 'correct-horse-battery'
				})
			})
		);
	});

	it('includes the email key when the caller supplies one', async () => {
		const spy = stubFetch();

		await bootstrap({
			setup_code: 'ABCD-EFGH-JKMN',
			display_name: 'Sam',
			password: 'correct-horse-battery',
			email: 'sam@example.com'
		});

		expect(spy).toHaveBeenCalledWith(
			'/api/auth/bootstrap',
			expect.objectContaining({
				body: JSON.stringify({
					setup_code: 'ABCD-EFGH-JKMN',
					display_name: 'Sam',
					password: 'correct-horse-battery',
					email: 'sam@example.com'
				})
			})
		);
	});
});

describe('saveMyEmail — the null/omitted distinction the claim page depends on', () => {
	it('sends an explicit null body for saveMyEmail(null), never an omitted key', async () => {
		const spy = stubFetch();

		await saveMyEmail(null);

		expect(spy).toHaveBeenCalledWith(
			'/api/auth/me',
			expect.objectContaining({ method: 'PATCH', body: JSON.stringify({ email: null }) })
		);
	});

	it('sends the string body for saveMyEmail("x@y.com")', async () => {
		const spy = stubFetch();

		await saveMyEmail('x@y.com');

		expect(spy).toHaveBeenCalledWith(
			'/api/auth/me',
			expect.objectContaining({ method: 'PATCH', body: JSON.stringify({ email: 'x@y.com' }) })
		);
	});

	it('sends current_password only when one is given', async () => {
		const spy = stubFetch();

		await saveMyEmail('x@y.com', 'hunter2');
		await saveMyEmail('x@y.com');

		expect(spy).toHaveBeenNthCalledWith(
			1,
			'/api/auth/me',
			expect.objectContaining({
				body: JSON.stringify({ email: 'x@y.com', current_password: 'hunter2' })
			})
		);
		expect(spy).toHaveBeenNthCalledWith(
			2,
			'/api/auth/me',
			expect.objectContaining({ body: JSON.stringify({ email: 'x@y.com' }) })
		);
	});
});
