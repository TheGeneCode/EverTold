import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { devices, expect, test, type Locator, type Page } from '@playwright/test';
import { manifestPath } from '../playwright.screenshots.config';
import { claimJournalerOn } from './journaler';
import { createViewerLink } from './steward';
import { claimViewerOn } from './viewer';
import { strings } from '../src/lib/strings';

// Regenerates docs/images/*.png — run through `just screenshots`, never by the main suite
// (the `.shot.ts` suffix is claimed by neither Playwright's nor Vitest's matcher).

interface Manifest {
	steward: { display_name: string; password: string; login_url: string };
	personas: { key: string; display_name: string; role: string; claim_url: string }[];
}

const OUT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../docs/images');

function persona(manifest: Manifest, key: string): Manifest['personas'][number] {
	const found = manifest.personas.find((p) => p.key === key);
	if (!found) throw new Error(`demo seed has no persona "${key}"`);
	return found;
}

/** Viewport-only PNG, taken once fonts are loaded and the screen's anchor element is up. */
async function shoot(page: Page, name: string, anchor: Locator): Promise<void> {
	await expect(anchor).toBeVisible();
	await page.evaluate(() => document.fonts.ready);
	await page.screenshot({
		path: path.join(OUT, `${name}.png`),
		animations: 'disabled',
		caret: 'hide'
	});
}

test('docs screenshots', async ({ browser }) => {
	const manifest = JSON.parse(fs.readFileSync(manifestPath, 'utf8')) as Manifest;
	fs.mkdirSync(OUT, { recursive: true });

	// 1 + 2: the Journaler on a phone.
	const marjorie = persona(manifest, 'marjorie');
	const phone = await browser.newContext({ ...devices['iPhone 13'], deviceScaleFactor: 2 });
	try {
		const page = await phone.newPage();
		await claimJournalerOn(page, marjorie.claim_url, marjorie.display_name);
		await shoot(page, 'journaler-today', page.getByTestId('todays-question-answer'));

		await page.getByTestId('todays-question-answer').click();
		await page
			.getByTestId('entry-body')
			.fill('We walked to the lake every Sunday. My father carried the picnic basket.');
		await expect(page.getByTestId('save-status')).toHaveText(strings.editor.savedShared, {
			timeout: 45_000
		});
		// The editor sits below the question banner and the title field; bring the story into view.
		await page.getByTestId('entry-body').scrollIntoViewIfNeeded();
		await shoot(page, 'journaler-write', page.getByTestId('entry-body'));
	} finally {
		await phone.close();
	}

	// 3: the Steward's people list, then a Viewer link minted through the real form. The demo
	// seed's own Viewer claim links go through the Journaler claim flow (they are issued with the
	// `claim` purpose), so a Viewer here has to come from the Steward UI.
	const desktop = { ...devices['Desktop Chrome'], viewport: { width: 1280, height: 800 } };
	let viewerClaimUrl: string;
	const stewardCtx = await browser.newContext({ ...desktop, deviceScaleFactor: 1 });
	try {
		const page = await stewardCtx.newPage();
		await page.goto(manifest.steward.login_url);
		await page.getByTestId('login-name').fill(manifest.steward.display_name);
		await page.getByTestId('login-password').fill(manifest.steward.password);
		await page.getByTestId('login-submit').click();
		await expect(page).toHaveURL(/\/admin$/);
		await shoot(page, 'steward-people', page.getByTestId('admin-person-row').first());
		viewerClaimUrl = await createViewerLink(page, 'Nora Ellis', marjorie.display_name);
	} finally {
		await stewardCtx.close();
	}

	// 4: a Viewer reading.
	const viewerCtx = await browser.newContext({ ...desktop, deviceScaleFactor: 1 });
	try {
		const page = await viewerCtx.newPage();
		await claimViewerOn(page, viewerClaimUrl);
		await page.getByTestId('feed-item').first().click();
		await expect(page).toHaveURL(/\/read\//);
		await shoot(page, 'viewer-reading', page.locator('h1').first());
	} finally {
		await viewerCtx.close();
	}
});
