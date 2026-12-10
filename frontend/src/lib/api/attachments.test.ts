import { describe, expect, it, vi } from 'vitest';
import { makeAttachment } from '#lib/sync/test-helpers.ts';
import {
	attachmentBlobUrl,
	attachmentsOfKind,
	restoreAttachment,
	setCaption,
	uploadAttachment
} from '#lib/api/attachments.ts';

describe('attachmentsOfKind', () => {
	it('filters by kind and orders by position', () => {
		const mk = (id: string, kind: 'photo' | 'audio', position: number) =>
			makeAttachment({ id, kind, position });

		const result = attachmentsOfKind(
			{
				attachments: [
					mk('b', 'photo', 2),
					mk('x', 'audio', 0),
					mk('a', 'photo', 0),
					mk('c', 'photo', 1)
				]
			},
			'photo'
		);

		expect(result.map((a) => a.id)).toEqual(['a', 'c', 'b']);
	});

	it('tolerates a missing array', () => {
		expect(attachmentsOfKind({}, 'photo')).toEqual([]);
	});
});

describe('attachmentBlobUrl', () => {
	it('encodes the id', () => {
		const url = attachmentBlobUrl('a/b');

		expect(url).toBe('/api/attachments/a%2Fb/blob');
	});

	it('handles plain alphanumeric ids', () => {
		const url = attachmentBlobUrl('abc123');

		expect(url).toBe('/api/attachments/abc123/blob');
	});

	it('encodes special characters', () => {
		const url = attachmentBlobUrl('id-with?special&chars=1');

		expect(url).toBe('/api/attachments/id-with%3Fspecial%26chars%3D1/blob');
	});

	it('handles an empty id without throwing (though the route 404s)', () => {
		const url = attachmentBlobUrl('');

		expect(url).toBe('/api/attachments//blob');
	});

	it('encodes a path-traversal attempt as a literal segment, not a path escape', () => {
		const url = attachmentBlobUrl('../../etc/passwd');

		expect(url).toBe('/api/attachments/..%2F..%2Fetc%2Fpasswd/blob');
	});
});

describe('uploadAttachment', () => {
	it('sends multipart with attachment_id and duration_ms and no hand-set content-type', async () => {
		const fetchFn = vi.fn(async () => new Response(JSON.stringify({ id: 'a' }), { status: 201 }));
		await uploadAttachment(
			'entry-1',
			{
				attachmentId: '11111111-1111-4111-8111-111111111111',
				blob: new Blob(['x'], { type: 'audio/webm' }),
				filename: 'voice.webm',
				durationMs: 1234.6
			},
			fetchFn as unknown as typeof fetch
		);

		const [url, init] = fetchFn.mock.calls[0] as unknown as [string, RequestInit];
		expect(url).toBe('/api/entries/entry-1/attachments');
		expect(init.method).toBe('POST');
		expect(init.headers).toBeUndefined();
		const form = init.body as FormData;
		expect(form.get('attachment_id')).toBe('11111111-1111-4111-8111-111111111111');
		expect(form.get('duration_ms')).toBe('1235');
		expect((form.get('file') as File).name).toBe('voice.webm');
	});

	async function send(extra: { width?: number | null; height?: number | null }): Promise<FormData> {
		const fetchFn = vi.fn(async () => new Response(JSON.stringify({ id: 'a' }), { status: 201 }));
		await uploadAttachment(
			'entry-1',
			{
				attachmentId: '11111111-1111-4111-8111-111111111111',
				blob: new Blob(['x'], { type: 'image/jpeg' }),
				filename: 'photo.jpg',
				...extra
			},
			fetchFn as unknown as typeof fetch
		);
		const [, init] = fetchFn.mock.calls[0] as unknown as [string, RequestInit];
		return init.body as FormData;
	}

	it('omits duration and sends dimensions only as a pair', async () => {
		const both = await send({ width: 1600.4, height: 1200 });
		expect(both.has('duration_ms')).toBe(false);
		expect(both.get('width')).toBe('1600');
		expect(both.get('height')).toBe('1200');

		const one = await send({ width: 1600, height: null });
		expect(one.has('width')).toBe(false);
		expect(one.has('height')).toBe(false);
	});
});

describe('setCaption', () => {
	it('sends null for a blank caption', async () => {
		const fetchFn = vi.fn(async () => new Response(JSON.stringify({ id: 'a' }), { status: 200 }));
		vi.stubGlobal('fetch', fetchFn);
		try {
			await setCaption('a', '   ');
		} finally {
			vi.unstubAllGlobals();
		}
		const [url, init] = fetchFn.mock.calls[0] as unknown as [string, RequestInit];
		expect(url).toBe('/api/attachments/a/caption');
		expect(init.method).toBe('PUT');
		expect(JSON.parse(init.body as string)).toEqual({ caption: null });
	});
});

describe('restoreAttachment', () => {
	it('POSTs to the restore route', async () => {
		const fetchFn = vi.fn(async () => new Response(JSON.stringify({ id: 'a' }), { status: 200 }));
		vi.stubGlobal('fetch', fetchFn);
		try {
			await restoreAttachment('a b');
		} finally {
			vi.unstubAllGlobals();
		}
		const [url, init] = fetchFn.mock.calls[0] as unknown as [string, RequestInit];
		expect(url).toBe('/api/attachments/a%20b/restore');
		expect(init.method).toBe('POST');
	});
});
