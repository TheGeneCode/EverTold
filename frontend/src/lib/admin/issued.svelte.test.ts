import { describe, expect, it } from 'vitest';
import { holdIssued, takeIssued } from '#lib/admin/issued.svelte.ts';
import type { IssuedLink } from '#lib/api/admin.ts';

function link(id = 'l1'): IssuedLink {
	return {
		id,
		purpose: 'claim',
		url: `https://example.com/join#token-${id}`,
		expires_at: '2026-08-03T00:00:00Z'
	};
}

describe('the one-time issued-link hand-off', () => {
	it('returns the link once and then null', () => {
		holdIssued('p1', link());

		expect(takeIssued('p1')).toEqual(link());
		expect(takeIssued('p1')).toBeNull();
	});

	it('ignores a link issued for another person, and leaves it available', () => {
		holdIssued('p1', link());

		expect(takeIssued('p2')).toBeNull();
		expect(takeIssued('p1')).toEqual(link());
	});

	it('returns null when nothing was ever held', () => {
		takeIssued('p1');

		expect(takeIssued('anyone')).toBeNull();
	});

	it('keeps only the most recent link when two are held in a row', () => {
		holdIssued('p1', link('first'));
		holdIssued('p1', link('second'));

		expect(takeIssued('p1')?.id).toBe('second');
		expect(takeIssued('p1')).toBeNull();
	});

	it('treats an empty-string person id like any other key, not a falsy bypass', () => {
		holdIssued('', link());

		expect(takeIssued('someone')).toBeNull();
		expect(takeIssued('')).toEqual(link());
	});
});
