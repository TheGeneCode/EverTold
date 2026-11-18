import { describe, expect, it, vi } from 'vitest';
import { ApiError } from '#lib/api/client.ts';
import { applyImport, previewImport, requestForm } from '#lib/api/imports.ts';
import { strings } from '#lib/strings.ts';

function respondWith(status: number, body?: unknown): typeof fetch {
	return (async () =>
		new Response(body === undefined ? null : JSON.stringify(body), {
			status,
			headers: { 'content-type': 'application/json' }
		})) as unknown as typeof fetch;
}

describe('requestForm', () => {
	it('sets no content-type', async () => {
		const fetchFn = vi.fn(async () => new Response('{}', { status: 200 }));
		const form = new FormData();
		form.append('file', new Blob(['x']), 'archive.zip');

		await requestForm('/admin/import/preview', form, fetchFn as unknown as typeof fetch);

		expect(fetchFn).toHaveBeenCalledWith('/api/admin/import/preview', {
			method: 'POST',
			credentials: 'same-origin',
			body: form
		});
		expect(fetchFn).toHaveBeenCalledWith(
			expect.any(String),
			expect.not.objectContaining({ headers: expect.anything() })
		);
	});

	it('throws ApiError carrying the backend detail on failure', async () => {
		const fetchFn = respondWith(400, { detail: "We couldn't read the choices you made." });

		const caught = await requestForm('/admin/import/apply', new FormData(), fetchFn).catch(
			(error) => error
		);

		expect(caught).toBeInstanceOf(ApiError);
		expect(caught).toMatchObject({
			status: 400,
			detail: "We couldn't read the choices you made."
		});
	});

	it('maps a network failure to an offline ApiError', async () => {
		const fetchFn = (async () => {
			throw new TypeError('Failed to fetch');
		}) as unknown as typeof fetch;

		const caught = await requestForm('/admin/import/preview', new FormData(), fetchFn).catch(
			(error) => error
		);

		expect(caught).toBeInstanceOf(ApiError);
		expect(caught).toMatchObject({ status: 0, detail: strings.errors.offline });
	});

	it('returns undefined for a 204 with no body, without attempting to parse one', async () => {
		const fetchFn = (async () => new Response(null, { status: 204 })) as unknown as typeof fetch;

		const value = await requestForm('/admin/import/apply', new FormData(), fetchFn);

		expect(value).toBeUndefined();
	});

	it('falls back to the generic message when the error body is not JSON', async () => {
		const fetchFn = (async () =>
			new Response('<html>502</html>', {
				status: 502,
				headers: { 'content-type': 'text/html' }
			})) as unknown as typeof fetch;

		const caught = await requestForm('/admin/import/apply', new FormData(), fetchFn).catch(
			(error) => error
		);

		expect(caught).toBeInstanceOf(ApiError);
		expect(caught).toMatchObject({ status: 502, detail: strings.errors.generic });
	});

	it('falls back to the generic message when detail is present but not a string', async () => {
		const fetchFn = respondWith(400, { detail: { nested: 'not a string' } });

		const caught = await requestForm('/admin/import/apply', new FormData(), fetchFn).catch(
			(error) => error
		);

		expect(caught).toMatchObject({ status: 400, detail: strings.errors.generic });
	});

	it('falls back to the generic message when the error body is a bare JSON array', async () => {
		const fetchFn = respondWith(400, ['not', 'an', 'object']);

		const caught = await requestForm('/admin/import/apply', new FormData(), fetchFn).catch(
			(error) => error
		);

		expect(caught).toMatchObject({ status: 400, detail: strings.errors.generic });
	});
});

describe('previewImport', () => {
	it('posts the file under a "file" field to /admin/import/preview', async () => {
		const fetchFn = vi.fn<typeof fetch>(async () => new Response('{"totals":{}}', { status: 200 }));
		vi.stubGlobal('fetch', fetchFn);
		const file = new File(['zip-bytes'], 'archive.zip');

		await previewImport(file);

		expect(fetchFn).toHaveBeenCalledTimes(1);
		const [path, init] = fetchFn.mock.calls[0];
		expect(path).toBe('/api/admin/import/preview');
		const form = init?.body as FormData;
		expect(form.get('file')).toBe(file);
		vi.unstubAllGlobals();
	});
});

describe('applyImport', () => {
	it('sends the file and JSON-stringified decisions as form fields', async () => {
		const fetchFn = vi.fn<typeof fetch>(async () => new Response('{"totals":{}}', { status: 200 }));
		vi.stubGlobal('fetch', fetchFn);
		const file = new File(['zip-bytes'], 'archive.zip');
		const decisions = [
			{
				archive_person_id: 'p1',
				action: 'map' as const,
				local_person_id: 'local1',
				restore_grant: true
			}
		];

		await applyImport(file, decisions);

		expect(fetchFn).toHaveBeenCalledTimes(1);
		const [, init] = fetchFn.mock.calls[0];
		const form = init?.body as FormData;
		expect(form.get('file')).toBe(file);
		expect(form.get('decisions')).toBe(JSON.stringify(decisions));
		vi.unstubAllGlobals();
	});
});
