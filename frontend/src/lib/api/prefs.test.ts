import { afterEach, describe, expect, it, vi } from 'vitest';
import { fetchMyPrefs, saveMyPrefs } from '#lib/api/prefs.ts';

function stubFetch(status = 200, body: unknown = {}): ReturnType<typeof vi.fn> {
	const spy = vi.fn(async () => new Response(JSON.stringify(body), { status }));
	vi.stubGlobal('fetch', spy);
	return spy;
}

afterEach(() => {
	vi.unstubAllGlobals();
});

describe('api/prefs', () => {
	it('fetchMyPrefs GETs /me/notifications', async () => {
		const spy = vi.fn(
			async () =>
				new Response(
					JSON.stringify({ email: 'sam@example.com', nudge: true, digest: true, answered: true }),
					{ status: 200 }
				)
		);

		await fetchMyPrefs(spy as unknown as typeof fetch);

		expect(spy).toHaveBeenCalledWith(
			'/api/me/notifications',
			expect.objectContaining({ method: 'GET' })
		);
	});

	it('saveMyPrefs omits keys the caller did not supply', async () => {
		const spy = stubFetch();

		await saveMyPrefs({ digest: false });

		expect(spy).toHaveBeenCalledWith(
			'/api/me/notifications',
			expect.objectContaining({ method: 'PATCH', body: JSON.stringify({ digest: false }) })
		);
	});
});
