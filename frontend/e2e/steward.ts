import { expect, type Page } from '@playwright/test';

export const STEWARD_NAME = 'Sam';
export const STEWARD_PASSWORD = 'correct-horse-battery';

/**
 * Sign the Steward in.
 *
 * The Steward already exists: `e2e/global-setup.ts` bootstraps them once before any spec
 * runs. That is deliberate — both Playwright projects share one uvicorn server and one
 * SQLite file with `fullyParallel` on, and bootstrap can only ever succeed once, so specs
 * racing for it left whoever lost stranded on /setup holding a 409.
 */
export async function signInAsSteward(page: Page): Promise<void> {
	await page.goto('/login');

	await page.getByTestId('login-name').fill(STEWARD_NAME);
	await page.getByTestId('login-password').fill(STEWARD_PASSWORD);
	await page.getByTestId('login-submit').click();

	await expect(page).toHaveURL(/\/admin$/);
}

/**
 * Create a Journaler and return the claim URL shown on the next screen.
 *
 * That URL is displayed exactly once, on the person page the create flow navigates to —
 * there is no endpoint that can hand it back later, by design.
 */
export async function createJournaler(page: Page, name: string): Promise<string> {
	await page.getByTestId('admin-add-journaler').click();
	await page.getByTestId('admin-journaler-name').fill(name);
	await page.getByTestId('admin-journaler-submit').click();

	await expect(page.getByTestId('person-name')).toContainText(name);
	return page.getByTestId('link-url').inputValue();
}

/** A name unique to this run, so the two projects cannot collide in one shared database. */
export function uniqueName(prefix: string): string {
	return `${prefix}-${Math.random().toString(36).slice(2, 8)}`;
}
