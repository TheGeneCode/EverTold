import { expect, test } from '@playwright/test';
import { createJournaler, signInAsSteward, uniqueName } from './steward';

test.describe.configure({ mode: 'serial' });

test('revoking a device locks that device out immediately', async ({ page, browser }) => {
	await signInAsSteward(page);

	const name = uniqueName('Grandpa');
	const claimUrl = await createJournaler(page, name);
	const personUrl = page.url();

	// The elder claims on a device of their own.
	const elder = await browser.newContext();
	const elderPage = await elder.newPage();
	await elderPage.goto(claimUrl);
	await expect(elderPage.getByTestId('join-greeting')).toContainText(name);

	// Back in admin, the device now shows up under this person.
	await page.goto(personUrl);
	const deviceRow = page.getByTestId('device-row').first();
	await expect(deviceRow).toBeVisible();
	await expect(deviceRow).toContainText('Last used today');

	await page.getByTestId('device-revoke').first().click();
	await expect(page.getByTestId('device-revoked').first()).toBeVisible();

	// The point of the test: a revoked cookie must produce the signed-out experience, not a
	// blank screen and not a crash. What a locked-out person actually sees is the sign-in
	// page, so that is what we assert — never a 401 body.
	await elderPage.goto('/');
	await expect(elderPage).toHaveURL(/\/login$/);
	await expect(elderPage.getByTestId('login-submit')).toBeVisible();

	await elder.close();
});
