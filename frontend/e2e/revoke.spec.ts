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

	// The revoked row leaves the live list and lands in the signed-out disclosure
	// (BACKLOG item 8): the Steward's list shows devices they can act on, history is folded.
	await expect(page.getByTestId('device-row')).toHaveCount(0);
	await page.getByTestId('device-previous-disclose').click();
	await expect(page.getByTestId('device-revoked').first()).toBeVisible();

	// The point of the test: a revoked cookie must produce the signed-out experience, not a
	// blank screen and not a crash — and, since this device belongs to an elder, never a
	// password prompt either (UX-PRINCIPLES §15). What a locked-out elder actually sees is
	// `/needs-link`, explaining warmly and naming who to ask, never a 401 body.
	await elderPage.goto('/');
	await expect(elderPage).toHaveURL(/\/needs-link$/);
	await expect(elderPage.getByTestId('needs-link')).toBeVisible();
	await expect(elderPage.getByTestId('login-submit')).not.toBeVisible();

	await elder.close();
});
