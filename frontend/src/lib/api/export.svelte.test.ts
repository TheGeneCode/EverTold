import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiError } from '#lib/api/client.ts';
import { downloadArchive, journalExportUrl } from '#lib/api/export.ts';
import { strings } from '#lib/strings.ts';

/**
 * `.svelte.test.ts` rather than `.test.ts`: `downloadArchive` touches the real DOM (an anchor
 * element, `URL.createObjectURL`), which the plain `server` Vitest project's `node` environment
 * does not provide — see `vite.config.ts`'s `client` project comment ("anything that mounts a
 * component or touches the DOM").
 */

function respondWith(
	status: number,
	body: unknown,
	headers: Record<string, string> = {}
): typeof fetch {
	return (async () =>
		new Response(typeof body === 'string' ? body : JSON.stringify(body), {
			status,
			headers
		})) as unknown as typeof fetch;
}

describe('journalExportUrl', () => {
	it('builds a bare url', () => {
		expect(journalExportUrl('j1')).toBe('/api/journals/j1/export');
	});

	it('encodes a selection', () => {
		const url = journalExportUrl('j1', {
			entryIds: ['e1', 'e2'],
			occurredFrom: '1970-01-01',
			occurredTo: '1980-12-31',
			eraLabel: 'the war years'
		});

		const [path, query] = url.split('?');
		const params = new URLSearchParams(query);
		expect(path).toBe('/api/journals/j1/export');
		expect(params.getAll('entry_id')).toEqual(['e1', 'e2']);
		expect(params.get('occurred_from')).toBe('1970-01-01');
		expect(params.get('occurred_to')).toBe('1980-12-31');
		expect(params.get('era_label')).toBe('the war years');
		expect(url).toContain('era_label=the+war+years');
	});

	it('omits entry_id entirely for an empty array (not one blank param)', () => {
		const url = journalExportUrl('j1', { entryIds: [] });
		expect(url).toBe('/api/journals/j1/export');
	});

	it('treats an empty-string filter as absent, not as a literal empty value', () => {
		// `if (selection.occurredFrom)` is a truthiness check: '' is as absent as undefined.
		const url = journalExportUrl('j1', { occurredFrom: '', occurredTo: '', eraLabel: '' });
		expect(url).toBe('/api/journals/j1/export');
	});

	it('percent-encodes era label characters that are meaningful in a query string', () => {
		const url = journalExportUrl('j1', { eraLabel: "Mom & Dad's 50th + a/b" });
		const [, query] = url.split('?');
		expect(new URLSearchParams(query).get('era_label')).toBe("Mom & Dad's 50th + a/b");
	});

	it('bare journal id with no selection produces no query string at all', () => {
		expect(journalExportUrl('j1', {})).not.toContain('?');
	});
});

describe('downloadArchive', () => {
	let capturedDownload: string | null;
	let capturedHref: string | null;

	beforeEach(() => {
		capturedDownload = null;
		capturedHref = null;
		vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (
			this: HTMLAnchorElement
		) {
			capturedDownload = this.download;
			capturedHref = this.href;
		});
		URL.createObjectURL = vi.fn(() => 'blob:mock-url');
		URL.revokeObjectURL = vi.fn();
	});

	afterEach(() => {
		vi.restoreAllMocks();
	});

	it('uses the server filename', async () => {
		const fetchFn = respondWith(200, 'zip-bytes', {
			'content-disposition': 'attachment; filename="evertold-ruth-2026-08-04.zip"'
		});

		await downloadArchive('/api/journals/j1/export', 'fallback.zip', fetchFn);

		expect(capturedDownload).toBe('evertold-ruth-2026-08-04.zip');
	});

	it('rejects a hostile filename', async () => {
		const fetchFn = respondWith(200, 'zip-bytes', {
			'content-disposition': 'attachment; filename="../../evil.zip"'
		});

		await downloadArchive('/api/journals/j1/export', 'fallback.zip', fetchFn);

		expect(capturedDownload).toBe('fallback.zip');
	});

	it('falls back when there is no content-disposition header at all', async () => {
		const fetchFn = respondWith(200, 'zip-bytes');

		await downloadArchive('/api/journals/j1/export', 'fallback.zip', fetchFn);

		expect(capturedDownload).toBe('fallback.zip');
	});

	it('falls back on an unquoted filename param (gap: the parser only matches quoted values)', async () => {
		const fetchFn = respondWith(200, 'zip-bytes', {
			'content-disposition': 'attachment; filename=plain.zip'
		});

		await downloadArchive('/api/journals/j1/export', 'fallback.zip', fetchFn);

		expect(capturedDownload).toBe('fallback.zip');
	});

	it('falls back on an RFC 5987 filename*= with no plain filename (gap: not parsed at all)', async () => {
		const fetchFn = respondWith(200, 'zip-bytes', {
			'content-disposition': "attachment; filename*=UTF-8''archive.zip"
		});

		await downloadArchive('/api/journals/j1/export', 'fallback.zip', fetchFn);

		expect(capturedDownload).toBe('fallback.zip');
	});

	it('prefers the plain filename when both filename and filename*= are present', async () => {
		const fetchFn = respondWith(200, 'zip-bytes', {
			'content-disposition': 'attachment; filename="safe-name.zip"; filename*=UTF-8\'\'archive.zip'
		});

		await downloadArchive('/api/journals/j1/export', 'fallback.zip', fetchFn);

		expect(capturedDownload).toBe('safe-name.zip');
	});

	it('falls back on an empty quoted filename', async () => {
		const fetchFn = respondWith(200, 'zip-bytes', {
			'content-disposition': 'attachment; filename=""'
		});

		await downloadArchive('/api/journals/j1/export', 'fallback.zip', fetchFn);

		expect(capturedDownload).toBe('fallback.zip');
	});

	it('rejects a backslash path-traversal attempt', async () => {
		const fetchFn = respondWith(200, 'zip-bytes', {
			'content-disposition': 'attachment; filename="..\\..\\evil.zip"'
		});

		await downloadArchive('/api/journals/j1/export', 'fallback.zip', fetchFn);

		expect(capturedDownload).toBe('fallback.zip');
	});

	it('rejects a non-ASCII filename', async () => {
		const fetchFn = respondWith(200, 'zip-bytes', {
			'content-disposition': 'attachment; filename="café-2026.zip"'
		});

		await downloadArchive('/api/journals/j1/export', 'fallback.zip', fetchFn);

		expect(capturedDownload).toBe('fallback.zip');
	});

	it('finds the filename param regardless of what precedes it', async () => {
		const fetchFn = respondWith(200, 'zip-bytes', {
			'content-disposition': 'attachment; size=123; filename="after-other-params.zip"'
		});

		await downloadArchive('/api/journals/j1/export', 'fallback.zip', fetchFn);

		expect(capturedDownload).toBe('after-other-params.zip');
	});

	it('reads the header regardless of its casing (Headers is case-insensitive)', async () => {
		const fetchFn = respondWith(200, 'zip-bytes', {
			'Content-Disposition': 'attachment; filename="mixed-case.zip"'
		});

		await downloadArchive('/api/journals/j1/export', 'fallback.zip', fetchFn);

		expect(capturedDownload).toBe('mixed-case.zip');
	});

	it('revokes the object url', async () => {
		const fetchFn = respondWith(200, 'zip-bytes', {
			'content-disposition': 'attachment; filename="memory.zip"'
		});

		await downloadArchive('/api/journals/j1/export', 'fallback.zip', fetchFn);

		expect(URL.revokeObjectURL).toHaveBeenCalledTimes(1);
		expect(capturedHref).toContain('blob:mock-url');
	});

	it('surfaces a server error', async () => {
		const fetchFn = respondWith(404, { detail: "We couldn't find that journal." });

		const caught = await downloadArchive(
			'/api/journals/gone/export',
			'fallback.zip',
			fetchFn
		).catch((error) => error);

		expect(caught).toBeInstanceOf(ApiError);
		expect(caught).toMatchObject({ status: 404, detail: "We couldn't find that journal." });
	});

	it('maps a network failure', async () => {
		const fetchFn = (async () => {
			throw new TypeError('Failed to fetch');
		}) as unknown as typeof fetch;

		const caught = await downloadArchive('/api/journals/j1/export', 'fallback.zip', fetchFn).catch(
			(error) => error
		);

		expect(caught).toBeInstanceOf(ApiError);
		expect(caught).toMatchObject({ status: 0, detail: strings.errors.offline });
	});
});
