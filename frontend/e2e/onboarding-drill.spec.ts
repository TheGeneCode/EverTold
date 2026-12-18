import { mkdirSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import type { BrowserContext, Page } from '@playwright/test';
import { expect, scan, test } from './fixtures';
import { origin } from '../playwright.drill.config';
import { claimJournalerOn } from './journaler';
import { STEWARD_NAME, STEWARD_PASSWORD, createJournaler, createViewerLink } from './steward';
import { E2E_SETUP_CODE } from './instances';
import { isOnOrigin } from './urls';
import { claimViewerOn, reloadUntil } from './viewer';
import { strings } from '../src/lib/strings';

/**
 * Phase 5: `plans/complete/mvp/README.md`'s "Definition of done (overall)" run end to end as one timed
 * sequence — fresh instance → Steward bootstrap → create a Journaler and two Viewers → all three
 * claim on separate devices → Grandma answers her first question → her family sees it.
 *
 * One `describe.serial` block because every step depends on the state the last one left behind.
 * Runs with no `globalSetup` (see `playwright.drill.config.ts`) against a wiped scratch data
 * directory, so Test 1's bootstrap is this instance's only one — which is also why this spec
 * cannot join the main suite.
 *
 * §16 ("≤2 screens before an elder can write") and §17 ("tap → big question → big text box →
 * Save, zero decisions required") are the rules under test; see Test 4 for the counted tap
 * sequence and docs/UX-AUDIT.md for where the results land.
 */
test.describe.serial('the onboarding friction drill', () => {
	const here = path.dirname(fileURLToPath(import.meta.url));
	const timings: Record<string, number> = {};
	let drillStart = 0;

	let stewardContext: BrowserContext;
	let stewardPage: Page;
	let grandmaContext: BrowserContext;
	let grandmaPage: Page;
	let kateContext: BrowserContext;
	let katePage: Page;
	let tomContext: BrowserContext;
	let tomPage: Page;

	let grandmaClaimUrl = '';
	let kateClaimUrl = '';
	let tomClaimUrl = '';

	test.beforeAll(async ({ browser }) => {
		// The Steward's own identity, kept alive across every test in this block — none of the
		// per-test `page`/`context` fixtures survive past the test that requested them, and the
		// Steward has work to do in three of the five.
		stewardContext = await browser.newContext();
		stewardPage = await stewardContext.newPage();
	});

	test.afterAll(async () => {
		await stewardContext.close();
		await grandmaContext?.close();
		await kateContext?.close();
		await tomContext?.close();
	});

	test('a fresh instance shows the setup screen and accepts a bootstrap', async () => {
		drillStart = Date.now();

		// A fresh instance has nowhere else to send anyone: '/' routes a signed-out, not-yet-set-up
		// visitor straight to '/setup' (session.ts's decideBootRoute).
		await stewardPage.goto('/');
		await expect(stewardPage).toHaveURL(/\/setup$/);

		// The first screen the product ever renders, and nothing has ever scanned it.
		expect(await scan(stewardPage)).toEqual([]);

		await stewardPage.getByTestId('setup-code').fill(E2E_SETUP_CODE);
		await stewardPage.getByTestId('setup-name').fill(STEWARD_NAME);
		await stewardPage.getByTestId('setup-password').fill(STEWARD_PASSWORD);
		await stewardPage.getByTestId('setup-submit').click();

		await expect(stewardPage).toHaveURL(/\/admin$/);
		await expect(stewardPage.getByTestId('admin-people')).toBeVisible();

		timings.bootstrap = Date.now() - drillStart;
	});

	test('the steward creates a journaler and two viewers', async () => {
		grandmaClaimUrl = await createJournaler(stewardPage, 'Grandma');

		// `createJournaler`/`createViewerLink` each leave the Steward on the person page they just
		// created, but `createViewerLink`'s journal picker only exists on `/admin` — the same
		// reason `signInAsNewViewer` (viewer.ts) goes back there before calling it.
		await stewardPage.goto('/admin');
		kateClaimUrl = await createViewerLink(stewardPage, 'Kate', 'Grandma');
		await stewardPage.goto('/admin');
		tomClaimUrl = await createViewerLink(stewardPage, 'Tom', 'Grandma');

		const urls = [grandmaClaimUrl, kateClaimUrl, tomClaimUrl];
		expect(new Set(urls).size, 'each claim link must be distinct').toBe(3);
		for (const url of urls) {
			// `isOnOrigin`, not `url.startsWith(origin)`: a prefix check would also pass a claim
			// link on a different port that merely has this one as a numeric prefix, or a host
			// that merely starts with the drill's host — see urls.test.ts.
			expect(isOnOrigin(url, origin), `${url} is not an absolute URL on the drill origin`).toBe(
				true
			);
		}

		timings.createPeople = Date.now() - drillStart;
	});

	test('all three claim on separate devices', async ({ browser }) => {
		// Three fresh contexts, never a shared one: claiming sets a session cookie, and a shared
		// jar would let the second claim land on top of the first — the same rule every other
		// spec's `claimJournalerOn`/`claimViewerOn` caller follows.
		grandmaContext = await browser.newContext();
		kateContext = await browser.newContext();
		tomContext = await browser.newContext();

		grandmaPage = await grandmaContext.newPage();
		await claimJournalerOn(grandmaPage, grandmaClaimUrl, 'Grandma', async (page) => {
			// '/join' is the one route phase 2 deliberately could not scan: a live, single-use
			// token only exists here, on the very first open of a real claim link.
			expect(await scan(page)).toEqual([]);
		});
		await expect(grandmaPage).toHaveURL(/\/home$/);
		await expect(grandmaPage.getByTestId('question-slot')).toBeVisible();

		katePage = await kateContext.newPage();
		await claimViewerOn(katePage, kateClaimUrl);
		await expect(katePage).toHaveURL(/\/feed$/);
		await expect(katePage.getByTestId('tab-feed')).toBeVisible();

		tomPage = await tomContext.newPage();
		await claimViewerOn(tomPage, tomClaimUrl);
		await expect(tomPage).toHaveURL(/\/feed$/);
		await expect(tomPage.getByTestId('tab-feed')).toBeVisible();

		timings.claims = Date.now() - drillStart;
	});

	test('grandma reaches a text box in at most three taps', async () => {
		const app = grandmaPage;

		/**
		 * §17: "tap notification/home → big question → big text box → Save. Zero decisions
		 * required."
		 * §16: "≤2 screens before they can write."
		 *
		 * Counted structurally, not by timing: a tap is one deliberate activation of a control.
		 * The count starts from the first screen after the claim — the elder has already tapped
		 * the link in their message, and that tap is not the app's to spend.
		 */
		let taps = 0;
		const route = ['home (question-slot)'];

		// Screen 1, zero taps spent: the question is already on screen.
		await expect(app.getByTestId('question-slot')).toBeVisible();
		await expect(app.locator('[data-primary]')).toHaveCount(1);

		await app.getByTestId('todays-question-answer').click();
		taps++;
		route.push('write (via todays-question-answer)');

		// Screen 2: a focusable text box, editable.
		await expect(app).toHaveURL(/\/write\?prompt=/);
		const body = app.getByTestId('entry-body');
		await expect(body).toBeVisible();
		await expect(body).toBeEditable();

		const sentence =
			"The kitchen smelled like cinnamon every Sunday morning, and that's the first thing I remember about home.";
		await body.fill(sentence);
		await expect(body).toHaveValue(sentence);

		expect(
			taps,
			`expected at most 3 taps to reach a text box; got ${taps} via ${route.join(' -> ')}`
		).toBeLessThanOrEqual(3);

		// Zero-decisions clause (§17): nothing the elder had to answer intervened between the
		// question and the text box, and the one control that got them here is still the only
		// primary action on the new screen.
		await expect(app.locator('dialog[open]')).toHaveCount(0);
		await expect(app.locator('[data-primary]')).toHaveCount(1);

		// The visibility override — the one control that could otherwise force a decision on this
		// path — does not mount until after Save (SaveBar.svelte renders it only once `saved` is
		// set), so it cannot be present on this screen. That is asserted present-but-optional in
		// the next test, at the point in the DOM where it actually exists.
	});

	test('the answer reaches both viewers', async () => {
		const app = grandmaPage;

		await app.getByTestId('entry-save').click();
		await expect(app.getByTestId('save-confirmation')).toHaveText(strings.publish.confirmShared);

		// §17's zero-decisions clause, continued: the visibility override is real and reachable
		// now, but it is optional — rendered, not focused, and Save already produced the
		// confirmation above with no decision required to reach it.
		const override = app.getByTestId('visibility-toggle');
		await expect(override).toBeVisible();
		await expect(override).not.toBeFocused();

		for (const viewer of [katePage, tomPage]) {
			const row = await reloadUntil(viewer, '/feed', (target) => target.getByTestId('feed-item'));
			await expect(row).toBeVisible();
		}

		timings.total = Date.now() - drillStart;
		// Five minutes of *machine* time — a smoke bound on the ten-minute *human* target from
		// Manual validation §C, not a budget. It will not flake on a shared machine.
		expect(timings.total).toBeLessThan(5 * 60 * 1000);

		const resultsDir = path.join(here, '..', 'test-results');
		mkdirSync(resultsDir, { recursive: true });
		const timingsJson = JSON.stringify(timings, null, 2);
		writeFileSync(path.join(resultsDir, 'drill-timings.json'), timingsJson);
		await test.info().attach('timings', { body: timingsJson, contentType: 'application/json' });
	});
});
