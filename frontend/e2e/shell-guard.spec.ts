import { expect, test } from '@playwright/test';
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
