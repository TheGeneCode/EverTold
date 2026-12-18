import type { Page } from '@playwright/test';
import { expect, test } from './fixtures';
import { signInAsNewJournaler } from './journaler';
import { aFamily } from './viewer';
import { signInAsSteward } from './steward';

// BACKLOG.md #1: the admin guard fixed in admin-guard.spec.ts closed only that one shell.
// routes/(journaler)/+layout.svelte and routes/(viewer)/+layout.svelte render their shells just
// as unconditionally, so the same stale-bookmark / back-forward / pasted-URL gap strands a
// mismatched person on the wrong shell instead of routing them via landingRouteFor.

test('a signed-in Steward who navigates to /home is redirected away, not shown the Journaler shell', async ({
	page
}) => {
	await signInAsSteward(page);
	await page.goto('/home');

	await expect(page).toHaveURL(/\/admin$/);
	await expect(page.getByTestId('tab-write')).not.toBeVisible();
});

test('a signed-in Steward who navigates to /feed is redirected away, not shown the Viewer shell', async ({
	page
}) => {
	await signInAsSteward(page);
	await page.goto('/feed');

	await expect(page).toHaveURL(/\/admin$/);
	await expect(page.getByTestId('tab-feed')).not.toBeVisible();
});

test('a signed-in Viewer who navigates to /home is redirected away, not shown the Journaler shell', async ({
	browser,
	page
}) => {
	const family = await aFamily(browser, page, 'ShellGV');
	try {
		await family.viewer.page.goto('/home');

		await expect(family.viewer.page).toHaveURL(/\/feed$/);
		await expect(family.viewer.page.getByTestId('tab-write')).not.toBeVisible();
	} finally {
		await family.dispose();
	}
});

test('a signed-in Journaler with no grants who navigates to /feed is redirected away, not shown the Viewer shell', async ({
	browser,
	page
}) => {
	const journaler = await signInAsNewJournaler(browser, page, 'ShellGJ');
	try {
		await journaler.page.goto('/feed');

		await expect(journaler.page).toHaveURL(/\/home$/);
		await expect(journaler.page.getByTestId('tab-feed')).not.toBeVisible();
	} finally {
		await journaler.dispose();
	}
});

// AGPL-3.0 §13: the About screen (source offer) is reachable from every role and signed out.
async function expectAboutScreen(page: Page): Promise<void> {
	await expect(page).toHaveURL(/\/about-evertold$/);
	await expect(page.getByTestId('about-version')).toContainText('Version');
	await expect(page.getByTestId('about-source-link')).toHaveAttribute('href', /^https:\/\//);
}

test('a Steward reaches About Evertold from the admin header', async ({ page }) => {
	await signInAsSteward(page);
	await page.getByTestId('nav-about-evertold').click();

	await expectAboutScreen(page);
});

test('a Journaler reaches About Evertold from Settings', async ({ browser, page }) => {
	const journaler = await signInAsNewJournaler(browser, page, 'ShellAJ');
	try {
		await journaler.page.getByTestId('settings-open').click();
		await journaler.page.getByTestId('settings-about-evertold-link').click();

		await expectAboutScreen(journaler.page);
	} finally {
		await journaler.dispose();
	}
});

test('a Viewer reaches About Evertold from Settings', async ({ browser, page }) => {
	const family = await aFamily(browser, page, 'ShellAV');
	try {
		await family.viewer.page.getByTestId('settings-open').click();
		await family.viewer.page.getByTestId('settings-about-evertold-link').click();

		await expectAboutScreen(family.viewer.page);
	} finally {
		await family.dispose();
	}
});

test('a signed-out visitor reaches About Evertold from the login screen', async ({ page }) => {
	await page.goto('/login');
	await page.getByTestId('login-about-evertold-link').click();

	await expectAboutScreen(page);
});
