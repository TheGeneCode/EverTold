import { readFileSync } from 'node:fs';
import { expect, test } from './fixtures';
import { signInAsSteward } from './steward';

// The release version has one source, `evertold.__version__`; test_release_metadata.py pins
// package.json to it. Reading it here keeps a version bump from failing this spec.
const RELEASE_VERSION: string = JSON.parse(
	readFileSync(new URL('../package.json', import.meta.url), 'utf-8')
).version;

test.describe.configure({ mode: 'serial' });

test('the API reports live health', async ({ request }) => {
	// The root screen used to carry this assertion, but `/` is now a page for no one: every
	// signed-in person is routed off it (see the next test), and signed-out visitors never
	// get there at all. The report itself is still the deploy smoke signal, so it is asserted
	// where it actually lives.
	const response = await request.get('/api/health');

	expect(response.ok()).toBe(true);
	const report = await response.json();
	expect(report.status).toBe('ok');
	expect(report.version).toBe(RELEASE_VERSION);
	expect(report.database.connected).toBe(true);
	// WAL is not a detail: without it the family's journal loses its concurrency guarantees.
	expect(report.database.journal_mode).toBe('wal');
	expect(report.database.schema_revision).not.toBeNull();
});

test('a signed-in steward is taken to their own screen, not the root page', async ({ page }) => {
	await signInAsSteward(page);

	await page.goto('/');

	await expect(page).toHaveURL(/\/admin$/);
});

test('a signed-out visitor is sent away rather than seeing the app', async ({ browser }) => {
	const stranger = await browser.newContext();
	const page = await stranger.newPage();

	await page.goto('/');

	// Either destination is correct depending on whether another spec has bootstrapped yet;
	// what matters is that the app itself is not served to someone signed out. Phase 7 changed
	// the set-up case from `/login` to `/needs-link` — a bare, unauthenticated `/` cannot be
	// told apart from an elder's dead-session deep link, so it gets the same kind landing
	// (with a `/login` link for the rare visitor who actually is the Steward).
	await expect(page).toHaveURL(/\/(setup|needs-link)$/);

	await stranger.close();
});

test('deep links fall back to the SPA shell', async ({ page }) => {
	// FastAPI must answer an unknown deep link with index.html (200), not a server 404,
	// so the client-side router — not the server — decides what the route renders. This
	// app defines no /some/deep/link route yet, so SvelteKit's own 404 page is the
	// correct outcome; what matters is that the shell booted at all.
	const response = await page.goto('/some/deep/link');

	expect(response?.status()).toBe(200);
	await expect(page.locator('link[href*="_app/immutable"]').first()).toBeAttached();

	// Prove the booted app really is Evertold: signing in reaches a real screen of it.
	await signInAsSteward(page);
	await expect(page.getByTestId('admin-add-journaler')).toBeVisible();
});

test('unknown API paths stay JSON 404s', async ({ request }) => {
	// The SPA catch-all must never swallow API routes into the shell.
	const response = await request.get('/api/nope');

	expect(response.status()).toBe(404);
	expect(response.headers()['content-type']).toContain('application/json');
});
