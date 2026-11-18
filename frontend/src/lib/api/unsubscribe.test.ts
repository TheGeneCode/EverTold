import { afterEach, describe, expect, it, vi } from 'vitest';
import { applyUnsubscribe } from '#lib/api/unsubscribe.ts';

function stubFetch(status = 200, body: unknown = { ok: true }): ReturnType<typeof vi.fn> {
	const spy = vi.fn(async () => new Response(JSON.stringify(body), { status }));
	vi.stubGlobal('fetch', spy);
	return spy;
}

afterEach(() => {
	vi.unstubAllGlobals();
});

describe('api/unsubscribe', () => {
	it('applyUnsubscribe posts token and kind', async () => {
		const spy = stubFetch();

		await applyUnsubscribe('a-raw-token', 'digest');

		expect(spy).toHaveBeenCalledWith(
			'/api/unsubscribe',
			expect.objectContaining({
				method: 'POST',
				body: JSON.stringify({ token: 'a-raw-token', kind: 'digest' })
			})
		);
	});

	it('resolves { ok: true } on success', async () => {
		stubFetch(200, { ok: true });

		await expect(applyUnsubscribe('tok', 'all')).resolves.toEqual({ ok: true });
	});
});
