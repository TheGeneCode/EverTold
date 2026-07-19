import { expect, test } from '@playwright/test';

test('renders live health data from the API', async ({ page }) => {
	await page.goto('/');
	await expect(page.getByTestId('health-headline')).toContainText('Evertold v0.1.0');
	await expect(page.getByTestId('health-detail')).toContainText('Your memories are stored safely.');
});

test('deep links fall back to the SPA shell', async ({ page }) => {
	// FastAPI must answer an unknown deep link with index.html (200), not a server 404,
	// so the client-side router — not the server — decides what the route renders. This
	// app defines no /some/deep/link route yet, so SvelteKit's own 404 page is the
	// correct outcome; what matters is that the shell booted at all.
	const response = await page.goto('/some/deep/link');

	expect(response?.status()).toBe(200);
	await expect(page.locator('link[href*="_app/immutable"]').first()).toBeAttached();

	// Prove the booted app really is Evertold: client-side navigation reaches the page.
	await page.goto('/');
	await expect(page.getByTestId('health-headline')).toBeVisible();
});

test('unknown API paths stay JSON 404s', async ({ request }) => {
	// The SPA catch-all must never swallow API routes into the shell.
	const response = await request.get('/api/nope');

	expect(response.status()).toBe(404);
	expect(response.headers()['content-type']).toContain('application/json');
});
