import { expect, test } from './fixtures';
import { signInAsSteward, uniqueName } from './steward';

test('signing out and back in reuses the same device row', async ({ page }) => {
	await signInAsSteward(page);

	// The Steward's own person page is where their device list lives. Reached through the
	// people list rather than a constructed URL, since the id is not known up front.
	await page.getByTestId('admin-people').getByText('Sam', { exact: false }).first().click();

	// This browser's row, named so this spec can find it again among the rows every other
	// parallel spec is adding to the same shared Steward.
	const label = uniqueName('Reuse');
	const currentRow = page
		.getByTestId('device-row')
		.filter({ hasText: "This is the device you're using right now." });
	await expect(currentRow).toHaveCount(1);
	await currentRow.getByTestId('device-name').fill(label);
	await currentRow.getByTestId('device-rename-save').click();
	await expect(page.getByTestId('device-renamed')).toBeVisible();
	const personUrl = page.url();

	// Sign out and straight back in, on the same browser context — the exact motion that
	// used to create phantom devices.
	await page.getByTestId('admin-sign-out').click();
	await expect(page).toHaveURL(/\/login$/);
	await signInAsSteward(page);
	await page.goto(personUrl);

	// The point of the test. Re-locate by "current", not by the label: the label lives in an
	// `<input>`'s value, which Playwright's text matching does not see (it only reads input
	// values for type="button"/"submit"). "Current" is unambiguous instead — this browser's
	// session cookie names exactly one row, which is the one carrying this label if reuse
	// worked. One row is live, still flagged as the device being read on, and no copy of the
	// label is sitting in the signed-out history.
	const reused = page
		.getByTestId('device-row')
		.filter({ hasText: "This is the device you're using right now." });
	await expect(reused).toHaveCount(1);
	await expect(reused.getByTestId('device-name')).toHaveValue(label);
	await expect(reused).toContainText('Last used today');
	await expect(page.getByTestId('device-previous-row').filter({ hasText: label })).toHaveCount(0);

	// Deliberately not covered here: revoking the Steward's own current session mid-flight
	// would sign this spec out before it can assert anything further, and "a Steward revoke
	// is never resurrected" is already pinned by the backend suite Phase 3 added.
});
