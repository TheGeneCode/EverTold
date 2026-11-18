import { describe, expect, it } from 'vitest';
import { attachmentBlobUrl } from '#lib/api/attachments.ts';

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
