import AxeBuilder from '@axe-core/playwright';
import { expect, test } from '@playwright/test';
import { signInAsSteward } from './steward';
import { strings } from '../src/lib/strings';

test('the manifest is served and well-formed', async ({ request }) => {
	const response = await request.get('/manifest.webmanifest');

	expect(response.status()).toBe(200);
	// Chrome refuses a manifest served as text/plain, which is what Python's mimetypes
	// registry guesses for `.webmanifest` unless the backend registers the type.
	expect(response.headers()['content-type']).toContain('application/manifest+json');
	const manifest = await response.json();
	expect(manifest.name).toBe('Evertold');
	// `standalone` is what removes the browser chrome and gives a Home-Screen launch its own,
	// far more durable storage counter — the reason installing matters at all.
	expect(manifest.display).toBe('standalone');
	expect(manifest.start_url).toBe('/');
	expect(manifest.icons).toHaveLength(3);
	expect(manifest.icons.map((icon: { purpose: string }) => icon.purpose)).toContain('maskable');
});

test('every manifest icon and the apple touch icon resolve', async ({ request }) => {
	const manifest = await (await request.get('/manifest.webmanifest')).json();
	const sources: string[] = [
		...manifest.icons.map((icon: { src: string }) => icon.src),
		// Not in the manifest on purpose: iOS ignores the manifest for the Home Screen icon.
		'/icons/apple-touch-icon.png'
	];

	for (const src of sources) {
		const response = await request.get(src);
		expect(response.status(), src).toBe(200);
		expect(response.headers()['content-type'], src).toContain('image/png');
	}
});

test('the shell links the manifest and the apple touch icon', async ({ page }) => {
	await page.goto('/');

	await expect(page.locator('link[rel=manifest]')).toHaveAttribute('href', '/manifest.webmanifest');
	// Matched on the resolved path, not the literal attribute: the browser hands back an
	// absolute URL here, and what actually matters is which file iOS will fetch.
	await expect(page.locator('link[rel=apple-touch-icon]')).toHaveAttribute(
		'href',
		/\/icons\/apple-touch-icon\.png$/
	);
	await expect(page.locator('meta[name=theme-color]')).toHaveAttribute('content', '#171717');
});

test('the service worker registers and controls the page', async ({ page, browserName }) => {
	test.skip(browserName !== 'chromium', 'service workers need Chromium under Playwright');

	await page.goto('/');
	await page.evaluate(() => navigator.serviceWorker.ready);

	// The first worker installs without claiming an already-loaded page, so control arrives on
	// the next navigation — which is exactly what an elder's next launch is.
	await page.reload();
	await expect
		.poll(() => page.evaluate(() => navigator.serviceWorker.controller !== null))
		.toBe(true);
});

test('the steward guide lists the iOS steps', async ({ page }) => {
	await signInAsSteward(page);
	await page.getByTestId('nav-install').click();

	await expect(page.getByTestId('install-guide')).toBeVisible();
	await expect(page.getByTestId('install-steps-ios').locator('li')).toHaveCount(
		strings.install.iosSteps.length
	);
	await expect(page.getByTestId('install-steps-android').locator('li')).toHaveCount(
		strings.install.androidSteps.length
	);
	await expect(page.getByTestId('install-steps-desktop').locator('li')).toHaveCount(
		strings.install.desktopSteps.length
	);
});

test('the install guide passes the axe sweep', async ({ page }) => {
	await signInAsSteward(page);
	await page.getByTestId('nav-install').click();
	await expect(page.getByTestId('install-guide')).toBeVisible();

	const results = await new AxeBuilder({ page })
		.withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'])
		.analyze();

	expect(
		results.violations
			.filter((violation) => violation.impact === 'serious' || violation.impact === 'critical')
			.map((violation) => violation.id)
	).toEqual([]);
});
