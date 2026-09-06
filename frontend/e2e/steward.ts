import { expect, type Page } from '@playwright/test';

export const STEWARD_NAME = 'Sam';
export const STEWARD_PASSWORD = 'correct-horse-battery';

/**
 * Sign the Steward in.
 *
 * The Steward already exists: `e2e/global-setup.ts` bootstraps them once, on every worker's own
 * backend, before any spec runs. That is deliberate — with `fullyParallel` on, bootstrap can
 * only ever succeed once per instance, so specs racing for it left whoever lost stranded on
 * /setup holding a 409. Each worker now has its own backend and its own SQLite file
 * (`e2e/instances.ts`), but the two Playwright *projects* (desktop-chromium, mobile-iphone)
 * still share a worker's instance across the run, which is why names still have to stay unique.
 */
export async function signInAsSteward(page: Page): Promise<void> {
	await page.goto('/login');

	await page.getByTestId('login-name').fill(STEWARD_NAME);
	await page.getByTestId('login-password').fill(STEWARD_PASSWORD);
	await page.getByTestId('login-submit').click();

	await expect(page).toHaveURL(/\/admin$/);
	await expectAdminReady(page);
}

/**
 * Wait until `/admin` has actually finished loading, not merely navigated to.
 *
 * `admin-people` is rendered only once `listPeople()` has resolved (both the list and the
 * empty state carry it), so it is the one signal that the page is settled. Without it, the
 * URL assertion above is satisfied the instant the redirect lands, and a click on the
 * "Add someone who writes" disclosure can fire against markup the first client render then
 * replaces — which silently reverts the `<details open>` the click just set, leaving the form
 * shut and the next `fill()` timing out 30s later. Rare when the suite is quiet, reproducible
 * roughly once per full `fullyParallel` run across both projects, and it surfaces as a
 * different innocent spec each time.
 */
async function expectAdminReady(page: Page): Promise<void> {
	await expect(page.getByTestId('admin-people')).toBeVisible();
}

/**
 * Create a Journaler and return the claim URL shown on the next screen.
 *
 * That URL is displayed exactly once, on the person page the create flow navigates to —
 * there is no endpoint that can hand it back later, by design.
 */
export async function createJournaler(page: Page, name: string): Promise<string> {
	// Also called straight after a bare `page.goto('/admin')`, so it cannot rely on
	// `signInAsSteward` having waited. Idempotent and cheap once the page is settled.
	await expectAdminReady(page);
	await page.getByTestId('admin-add-journaler').click();
	await page.getByTestId('admin-journaler-name').fill(name);
	await page.getByTestId('admin-journaler-submit').click();

	await expect(page.getByTestId('person-name')).toContainText(name);
	return page.getByTestId('link-url').inputValue();
}

/**
 * A name unique to this run — each worker has its own SQLite file now, but the two Playwright
 * projects still share a worker's instance across the run, so they can still collide.
 */
export function uniqueName(prefix: string): string {
	return `${prefix}-${Math.random().toString(36).slice(2, 8)}`;
}

/**
 * The journal id, taken from the link the person page shows to its facts panel.
 *
 * Works right after `createJournaler` (or `signInAsNewJournaler`, which leaves the Steward's
 * page on the same person page): there is no endpoint that hands a journal id back on its
 * own, by design, so the person page's own link is the one place it is exposed.
 */
export async function journalIdFromPersonPage(page: Page): Promise<string> {
	const href = await page.getByTestId('person-facts-link').getAttribute('href');
	expect(href, 'the person page must link to their facts panel').not.toBeNull();
	return href!.split('/')[3] ?? '';
}

/**
 * Create a Viewer for an existing Journaler's journal and return the claim URL, the same
 * shape as `createJournaler`.
 *
 * Requires the Steward to already be on `/admin` with `journalerName` present in the people
 * list — the journal picker only lists people who already write a journal.
 */
export async function createViewerLink(
	page: Page,
	name: string,
	journalerName: string
): Promise<string> {
	await expectAdminReady(page);
	await page.getByTestId('admin-add-viewer').click();
	await page.getByTestId('admin-viewer-name').fill(name);
	await page.getByTestId('admin-viewer-journal').selectOption({ label: journalerName });
	await page.getByTestId('admin-viewer-submit').click();

	await expect(page.getByTestId('person-name')).toContainText(name);
	return page.getByTestId('link-url').inputValue();
}
