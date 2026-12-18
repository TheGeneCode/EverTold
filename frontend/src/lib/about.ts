import { strings } from '#lib/strings.ts';

/** Mirrors `AboutReport` in backend/src/evertold/api/about.py. */
export interface AboutReport {
	name: string;
	version: string;
	licence: string;
	source_url: string;
}

/** What the About screen renders. */
export interface AboutView {
	versionLine: string;
	sourceUrl: string;
}

/**
 * Upstream source — shown only when `/api/about` is unreachable (an offline elder device).
 * The backend default in config.py is the source of truth; this is the offline fallback.
 */
export const UPSTREAM_SOURCE_URL = 'https://github.com/TheGeneCode/EverTold';

/** Pure: a report (or null when the fetch failed) to display copy. Never throws. */
export function describeAbout(report: AboutReport | null): AboutView {
	if (!report) {
		return { versionLine: strings.about.versionUnknown, sourceUrl: UPSTREAM_SOURCE_URL };
	}
	return {
		versionLine: strings.about.version(report.version),
		sourceUrl: report.source_url.trim() ? report.source_url : UPSTREAM_SOURCE_URL
	};
}

/** Fetches `/api/about`; `fetchFn` is injectable so tests need no network. Throws on !ok. */
export async function fetchAbout(fetchFn: typeof fetch = fetch): Promise<AboutReport> {
	const response = await fetchFn('/api/about');
	if (!response.ok) {
		throw new Error(`about request failed: ${response.status}`);
	}
	return (await response.json()) as AboutReport;
}
