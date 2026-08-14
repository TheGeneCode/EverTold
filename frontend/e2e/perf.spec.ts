import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import type { Page } from '@playwright/test';
import { expect, test } from './fixtures';
import { journalIdFromPersonPage } from './steward';
import { signInAsNewJournaler, warmShell } from './journaler';
import { reloadUntil } from './viewer';

/**
 * Performance smoke bounds (docs/UX-AUDIT.md's remaining brief clause): cold app-shell load
 * from cache, mirror hydration, and search each "feel instant" on a mid-range Android profile.
 *
 * Smoke bounds, not budgets — each is roughly 4× the target *feel* figure (see the brief's own
 * "fix egregious offenders only" instruction and `docs/UX-AUDIT.md`'s Performance subsection).
 * A tight threshold on a machine sharing Playwright's worker pool produces flakes, and a flaky
 * perf gate gets deleted within a month, which is worse than no gate at all.
 */

const here = path.dirname(fileURLToPath(import.meta.url));
const timingsPath = path.join(here, '..', 'test-results', 'perf-timings.json');

/**
 * Read-merge-write, not a shared in-memory object flushed once in `afterAll`: `workers: 2`
 * (playwright.config.ts) runs this file's three tests across separate processes, each with its
 * own module state, so an `afterAll` in one worker would overwrite whatever the other worker's
 * `afterAll` had already written and silently drop a key.
 */
function recordTiming(key: string, elapsedMs: number): void {
	mkdirSync(path.dirname(timingsPath), { recursive: true });
	let existing: Record<string, number> = {};
	try {
		existing = JSON.parse(readFileSync(timingsPath, 'utf-8'));
	} catch {
		// First writer, or a prior run left nothing readable — start fresh either way.
	}
	existing[key] = elapsedMs;
	writeFileSync(timingsPath, JSON.stringify(existing, null, 2));
}

/**
 * A mid-range Android, approximated.
 *
 * 4× CPU slowdown and a "Fast 3G"-ish network is the standard stand-in for a mid-range
 * handset. It is an approximation by construction — the point is to catch a change that makes
 * the app *dramatically* worse on a slow device, not to predict a specific phone's numbers.
 * Chromium-only: CDP is not available in WebKit or Firefox under Playwright.
 */
async function throttled(page: Page): Promise<void> {
	const client = await page.context().newCDPSession(page);
	await client.send('Emulation.setCPUThrottlingRate', { rate: 4 });
	await client.send('Network.emulateNetworkConditions', {
		offline: false,
		latency: 150,
		downloadThroughput: (1.6 * 1024 * 1024) / 8,
		uploadThroughput: (750 * 1024) / 8
	});
}

test('the app shell loads from cache in under four seconds on a slow phone', async ({
	browser,
	page,
	browserName
}) => {
	test.skip(browserName !== 'chromium', 'CDP throttling is Chromium-only');

	const journaler = await signInAsNewJournaler(browser, page, 'PerfShell');
	try {
		const app = journaler.page;
		await warmShell(app);
		await throttled(app);

		const start = Date.now();
		await app.reload();
		await expect(app.getByTestId('question-slot')).toBeVisible();
		const elapsed = Date.now() - start;

		recordTiming('shellFromCache', elapsed);
		await test.info().attach('shell-from-cache-ms', { body: String(elapsed) });

		// Target feel is ~1s; 4s is the smoke bound with headroom for a shared worker pool. A
		// regression that actually matters will blow well past this, not skim under it.
		expect(elapsed).toBeLessThan(4000);
	} finally {
		await journaler.dispose();
	}
});

test('the mirror hydrates the journal list in under three seconds on a slow phone', async ({
	browser,
	page,
	request,
	browserName
}) => {
	test.skip(browserName !== 'chromium', 'CDP throttling is Chromium-only');

	const journaler = await signInAsNewJournaler(browser, page, 'PerfMirror');
	try {
		// `page` is the Steward's page, left on the fresh journal's person page by
		// `signInAsNewJournaler` — the one place a journal id is exposed (steward.ts). 50, not
		// 500: this measures hydration, not paging — 500 is test 3's sibling below.
		const journalId = await journalIdFromPersonPage(page);
		const response = await request.post('/api/dev/bulk-entries', {
			data: { journal_id: journalId, count: 50 }
		});
		expect(response.ok(), await response.text()).toBe(true);

		const app = journaler.page;
		// Drain the pull online first: `/journal`'s mirror-read effect runs once per mount and
		// does not react to a sync that lands after it, so a single goto right after seeding
		// races the pull (confirmed by instrumenting the fetch timeline — the pull itself lands
		// in well under 100ms, but the one-shot read can still capture the DB before it writes).
		// `reloadUntil` is the harness's answer to exactly that shape of race (see its own
		// comment in viewer.ts): a fresh load is retried, and once the first attempt's pull has
		// landed in the durable mirror, a later attempt's read finds it already there.
		await reloadUntil(app, '/journal', (target) => target.getByTestId('journal-entry'));

		// Warms the service-worker cache without disturbing the mirror data just pulled —
		// IndexedDB survives a reload.
		await warmShell(app, '/journal');
		await throttled(app);
		// Offline is what makes this a *mirror* measurement rather than a network one — an
		// online version of this test would silently measure the API instead of Dexie.
		await app.context().setOffline(true);

		const start = Date.now();
		await app.reload();
		await expect.poll(() => app.getByTestId('journal-entry').count()).toBeGreaterThan(0);
		const elapsed = Date.now() - start;

		recordTiming('mirrorHydration', elapsed);
		await test.info().attach('mirror-hydration-ms', { body: String(elapsed) });

		expect(elapsed).toBeLessThan(3000);
	} finally {
		await journaler.dispose();
	}
});

test('search returns its first result in under three seconds on a slow phone', async ({
	browser,
	page,
	request,
	browserName
}) => {
	test.skip(browserName !== 'chromium', 'CDP throttling is Chromium-only');
	// 500 entries plus a throttled network round trip is a genuinely slow test; the default
	// budget is sized for the unthrottled suite.
	test.slow();

	const journaler = await signInAsNewJournaler(browser, page, 'PerfSearch');
	try {
		// Search over a trivial corpus proves nothing — 500 entries, same as the edge-states
		// bulk-seed test, so the index actually has work to do.
		const journalId = await journalIdFromPersonPage(page);
		const response = await request.post('/api/dev/bulk-entries', {
			data: { journal_id: journalId, count: 500 }
		});
		expect(response.ok(), await response.text()).toBe(true);

		const app = journaler.page;
		await throttled(app);
		await app.goto('/find');

		// `bulk.py`'s `_SUBJECTS` vocabulary — "grandma's quilt" appears in every bulk-seeded
		// title/body, so a search for it always has a hit to find.
		await app.getByTestId('search-input').fill('quilt');

		const start = Date.now();
		await app.getByTestId('search-submit').click();
		await expect(app.getByTestId('search-hit').first()).toBeVisible();
		const elapsed = Date.now() - start;

		recordTiming('search', elapsed);
		await test.info().attach('search-ms', { body: String(elapsed) });

		expect(elapsed).toBeLessThan(3000);
	} finally {
		await journaler.dispose();
	}
});
