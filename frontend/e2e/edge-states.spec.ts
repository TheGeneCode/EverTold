import { expect, scan, test } from './fixtures';
import { claimJournalerOn, signInAsNewJournaler, warmShell, writeOffline } from './journaler';
import {
	STEWARD_NAME,
	createJournaler,
	journalIdFromPersonPage,
	signInAsSteward,
	uniqueName
} from './steward';
import { reloadUntil } from './viewer';
import { strings } from '../src/lib/strings';

/**
 * Phase 4: the six states UX-PRINCIPLES §18 ("empty states teach") and §19 ("every list is
 * forgiving of size") exist for — a brand-new journal, a 500-entry journal, an empty question
 * pile, a cold offline first launch, a warmed offline launch, a revoked device, and an
 * already-used claim link. Every test proves the same three things (the state is named, it
 * offers a way forward, it passes axe) plus whatever is specific to that state.
 */

test('a brand-new journal teaches instead of showing a blank list', async ({ browser, page }) => {
	const journaler = await signInAsNewJournaler(browser, page, 'Fresh');
	try {
		const app = journaler.page;

		await app.goto('/journal');
		const empty = app.getByTestId('journal-empty');
		await expect(empty).toBeVisible();
		// Matches the teaching copy itself, not just "some text" — a bare "No entries" would
		// also satisfy toBeVisible().
		await expect(empty).toContainText(strings.journal.empty);
		const action = app.getByRole('link', { name: strings.journal.emptyAction });
		await expect(action).toBeVisible();
		const box = await action.boundingBox();
		expect(box?.height ?? 0).toBeGreaterThanOrEqual(56);
		expect(await scan(app)).toEqual([]);

		// §18's own example: a brand-new journal still shows today's question on Home.
		await app.goto('/home');
		await expect(app.getByTestId('question-slot')).toBeVisible();
		await expect(app.getByTestId('todays-question-text')).not.toHaveText('');
	} finally {
		await journaler.dispose();
	}
});

test('a journal with five hundred entries still looks intentional', async ({
	browser,
	page,
	request
}) => {
	test.slow();
	// Chromium only: pulling and applying 500 rows into Dexie in one `drainPull` batch loop
	// hangs indefinitely on WebKit under Playwright (reproduced directly — three ~200-row
	// batches land, then the fourth transaction never settles). A real Safari/WebKit-engine
	// pass is out of scope regardless — see docs/UX-AUDIT.md's own "iOS is emulated, not
	// real" deviation — and Manual Validation §A is the authoritative real-device check for
	// this exact state (a real Android/Chrome phone, per its own instructions).
	test.skip(test.info().project.name !== 'desktop-chromium', 'WebKit hangs on a 500-row pull');

	const journaler = await signInAsNewJournaler(browser, page, 'Bulk');
	try {
		// `page` is the Steward's page, left on the fresh journal's person page by
		// `signInAsNewJournaler` — the one place a journal id is exposed (steward.ts).
		const journalId = await journalIdFromPersonPage(page);
		const response = await request.post('/api/dev/bulk-entries', {
			data: { journal_id: journalId, count: 500 }
		});
		expect(response.ok(), await response.text()).toBe(true);
		expect((await response.json()).created).toBe(500);

		const app = journaler.page;
		// Seeded server-side, behind the client's own outbox: this is the SAME already-running
		// page, not a cross-context hand-off, so one `goto` is enough — `engine.start()`'s
		// immediate `syncNow()` drains every batch (`drainPull`'s own loop) in one continuous
		// session. Deliberately not `reloadUntil`: its repeat-`goto` polling would abort that
		// drain mid-batch on every attempt.
		await app.goto('/journal');
		await expect(app.getByTestId('journal-entry').first()).toBeVisible({ timeout: 15_000 });

		// §8: a 500-row list must not push the fixed tab bar off-screen.
		await expect(app.locator('nav[aria-label="Main"]')).toBeVisible();

		const overflow = await app.evaluate(() => ({
			scrollWidth: document.documentElement.scrollWidth,
			clientWidth: document.documentElement.clientWidth
		}));
		expect(overflow.scrollWidth).toBeLessThanOrEqual(overflow.clientWidth + 1);

		expect(await scan(app)).toEqual([]);
	} finally {
		await journaler.dispose();
	}
});

test('a pile with no questions in it says so kindly', async ({ browser, page }) => {
	const journaler = await signInAsNewJournaler(browser, page, 'NoQ');
	try {
		const app = journaler.page;
		await app.goto('/questions');

		// The pile (`listPile`, what this screen shows) and the reservoir draw Home offers
		// (`TodaysQuestion`) are different things — a fresh journal's pile only gains rows once
		// something is asked, saved for later, or skipped, so it genuinely starts empty here.
		await expect(app.getByTestId('questions-empty')).toHaveText(strings.prompts.myQuestionsEmpty);
		await expect(app.getByTestId('questions-composer')).toBeVisible();
		expect(await scan(app)).toEqual([]);
	} finally {
		await journaler.dispose();
	}
});

test.describe('offline first launch', () => {
	// Same constraint as offline.spec.ts: context.setOffline + service workers is not reliable
	// in WebKit under Playwright, and a flaky version of this is worse than none.
	test.skip(
		({ browserName }) => browserName !== 'chromium',
		'context.setOffline + service workers need Chromium'
	);

	test('a first launch with no network explains itself and offers a way back', async ({
		browser
	}) => {
		// A truly zero-byte-cache visit cannot render anything in any browser — no service
		// worker can install before its own first successful fetch, so `setOffline(true)`
		// ahead of a context's very first `goto` just fails the navigation outright
		// (`net::ERR_INTERNET_DISCONNECTED`, confirmed empirically), the same dead end Manual
		// Validation §B exists to check on real hardware. What this test proves instead is the
		// state one step short of that and the one the code actually has a path for: the shell
		// has installed (one prior visit, signed out — never claimed) and this launch has no
		// connection and no cached identity, which is exactly what `bootStatus()`
		// (`src/routes/+layout.svelte`) treats as unrecoverable and shows `boot-error` for.
		const context = await browser.newContext();
		const page = await context.newPage();
		try {
			await warmShell(page, '/needs-link');

			await context.setOffline(true);
			await page.goto('/');

			const bootError = page.getByTestId('boot-error');
			await expect(bootError).toBeVisible();
			await expect(bootError).toHaveText(strings.errors.offline);

			await context.setOffline(false);
			await page.reload();
			await expect(page.getByTestId('needs-link')).toBeVisible();
			await expect(page.getByTestId('boot-error')).toHaveCount(0);
		} finally {
			await context.close();
		}
	});

	test('a launch with no network but a warmed shell still works', async ({ browser, page }) => {
		const journaler = await signInAsNewJournaler(browser, page, 'Warm');
		try {
			const app = journaler.page;
			await warmShell(app);

			await app.context().setOffline(true);
			await app.reload();

			// The state that actually matters for an elder in a dead spot: installed and
			// offline must just work, never explain itself.
			await expect(app.getByTestId('question-slot')).toBeVisible();
			await expect(app.getByTestId('boot-error')).toHaveCount(0);
		} finally {
			await journaler.dispose();
		}
	});
});

test('a revoked device lands somewhere kind, not on a locked door', async ({ browser, page }) => {
	// Same constraint as offline.spec.ts: context.setOffline + service workers is not reliable
	// in WebKit under Playwright, and a flaky version of this is worse than none.
	test.skip(test.info().project.name !== 'desktop-chromium', 'context.setOffline needs Chromium');

	const journaler = await signInAsNewJournaler(browser, page, 'Revoke');
	try {
		const app = journaler.page;
		await warmShell(app);
		await app.context().setOffline(true);
		await writeOffline(app, `A draft nobody has seen yet — ${uniqueName('draft')}`);
		await app.context().setOffline(false);

		// `page` is the Steward's page, left on this journaler's own person page since before
		// the elder claimed — reload to see the device row the claim just created.
		await page.reload();
		const deviceRow = page.getByTestId('device-row').first();
		await expect(deviceRow).toBeVisible();
		await page.getByTestId('device-revoke').first().click();

		// The revoked row leaves the live list and lands in the signed-out disclosure
		// (BACKLOG item 8): the Steward's list shows devices they can act on, history is folded.
		await expect(page.getByTestId('device-row')).toHaveCount(0);
		await page.getByTestId('device-previous-disclose').click();
		await expect(page.getByTestId('device-revoked').first()).toBeVisible();

		await app.reload();
		await expect(app).toHaveURL(/\/needs-link$/);
		const needsLink = app.getByTestId('needs-link');
		await expect(needsLink).toBeVisible();
		await expect(app.getByText(strings.needsLink.action(STEWARD_NAME))).toBeVisible();
		const copy = (await needsLink.textContent()) ?? '';
		expect(copy.toLowerCase()).not.toMatch(/unauthorized|revoked|denied|401|403/);
		expect(await scan(app)).toEqual([]);

		// The draft is not silently gone: `wipeMirror` (mirror.ts) deliberately never touches
		// the outbox, so reissuing a link and signing back in on the SAME context lets the
		// write it was still holding finish the push it never got to make.
		await page.getByTestId('link-reissue').click();
		const newClaimUrl = await page.getByTestId('link-url').inputValue();
		await claimJournalerOn(app, newClaimUrl, journaler.name);

		await reloadUntil(app, '/journal', (target) => target.getByTestId('journal-entry'), 15_000);
		await expect(app.getByTestId('journal-entry')).toHaveCount(1);
	} finally {
		await journaler.dispose();
	}
});

test('an already-used claim link explains itself and names who to ask', async ({
	browser,
	page
}) => {
	await signInAsSteward(page);
	const name = uniqueName('Used');
	const claimUrl = await createJournaler(page, name);

	const elder = await browser.newContext();
	const elderPage = await elder.newPage();
	await elderPage.goto(claimUrl);
	await expect(elderPage.getByTestId('join-greeting')).toContainText(name);

	const stranger = await browser.newContext();
	const strangerPage = await stranger.newPage();
	try {
		await strangerPage.goto(claimUrl);

		await expect(strangerPage.getByTestId('join-unusable')).toBeVisible();
		await expect(strangerPage.getByText(strings.join.unusableBody(STEWARD_NAME))).toBeVisible();

		const bodyText = (await strangerPage.locator('main').textContent()) ?? '';
		expect(bodyText).not.toMatch(/\b\d{3}\b/);
		expect(bodyText.toLowerCase()).not.toMatch(/invalid|token/);

		expect(await scan(strangerPage)).toEqual([]);
	} finally {
		await elder.close();
		await stranger.close();
	}
});
