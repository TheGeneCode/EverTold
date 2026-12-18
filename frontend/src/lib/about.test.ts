import { describe, expect, it, vi } from 'vitest';
import { UPSTREAM_SOURCE_URL, describeAbout, fetchAbout, type AboutReport } from '#lib/about.ts';
import { strings } from '#lib/strings.ts';

function report(overrides: Partial<AboutReport> = {}): AboutReport {
	return {
		name: 'Evertold',
		version: '1.0.0',
		licence: 'AGPL-3.0-or-later',
		source_url: 'https://example.org/our-fork',
		...overrides
	};
}

describe('describeAbout', () => {
	it('maps a report to the version line and its own source url', () => {
		expect(describeAbout(report())).toEqual({
			versionLine: 'Version 1.0.0',
			sourceUrl: 'https://example.org/our-fork'
		});
	});

	it('falls back to the upstream source and "version unknown" when offline', () => {
		expect(describeAbout(null)).toEqual({
			versionLine: strings.about.versionUnknown,
			sourceUrl: UPSTREAM_SOURCE_URL
		});
	});

	it('falls back to the upstream source when source_url is blank', () => {
		expect(describeAbout(report({ source_url: '' })).sourceUrl).toBe(UPSTREAM_SOURCE_URL);
		expect(describeAbout(report({ source_url: '   ' })).sourceUrl).toBe(UPSTREAM_SOURCE_URL);
	});
});

describe('fetchAbout', () => {
	it('requests /api/about and resolves the JSON', async () => {
		const fetchFn = vi.fn(async () => new Response(JSON.stringify(report()), { status: 200 }));

		await expect(fetchAbout(fetchFn as unknown as typeof fetch)).resolves.toEqual(report());
		expect(fetchFn).toHaveBeenCalledWith('/api/about');
	});

	it('rejects on a non-2xx status', async () => {
		const fetchFn = (async () => new Response(null, { status: 500 })) as unknown as typeof fetch;

		await expect(fetchAbout(fetchFn)).rejects.toThrow('500');
	});
});
