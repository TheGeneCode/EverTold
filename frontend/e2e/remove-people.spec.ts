import { expect, test } from './fixtures';
import { createJournaler, createViewerLink, signInAsSteward, uniqueName } from './steward';
import { claimAsJournaler } from './journaler';
import { publishEntry } from './viewer';
import { strings } from '../src/lib/strings';

/**
 * Taking somebody out of the family and putting them back, end to end. The pure warning/filter
 * logic (`lib/admin/removal.ts`) and the component's own render cases have a full Vitest
 * backstop (`lib/admin/removal.test.ts`); these specs are the only place that prove the button
 * actually reaches the server, the people list actually splits, and restore actually undoes it.
 */

test('a removed Viewer disappears from the main list and reappears under Removed', async ({
	page
}) => {
	await signInAsSteward(page);

	const journalerName = uniqueName('RmA');
	await createJournaler(page, journalerName);

	await page.goto('/admin');
	const viewerName = uniqueName('RmV');
	await createViewerLink(page, viewerName, journalerName);

	await page.getByTestId('person-remove-disclose').click();
	await page.getByTestId('person-remove').click();
	await expect(page.getByTestId('person-removed-banner')).toBeVisible();

	await page.getByRole('link', { name: strings.admin.navPeople, exact: true }).click();

	await expect(page.getByTestId('admin-person-row').filter({ hasText: viewerName })).toHaveCount(0);

	await page.getByTestId('admin-removed-people').click();
	await expect(
		page.getByTestId('admin-removed-person-row').filter({ hasText: viewerName })
	).toBeVisible();
});

test('removing a journaler warns and offers an export link, and restore brings them back', async ({
	browser,
	page
}) => {
	test.slow();

	await signInAsSteward(page);

	const journalerName = uniqueName('RmJ');
	const claimUrl = await createJournaler(page, journalerName);
	const personUrl = page.url();

	const journaler = await claimAsJournaler(browser, claimUrl, journalerName);
	try {
		const title = `Memory — ${uniqueName('mem')}`;
		await publishEntry(journaler.page, title, 'A memory worth keeping.');

		// Reload the Steward's own copy of this person's page: the entry was just written on a
		// second browser context, so the impact this page fetched on first load is stale.
		await page.goto(personUrl);
		await expect(page.getByTestId('person-name')).toContainText(journalerName);

		await page.getByTestId('person-remove-disclose').click();

		const warnings = page.getByTestId('person-remove-warnings');
		await expect(warnings).toContainText(journalerName);
		await expect(warnings).toContainText('1 memory');

		await expect(page.getByTestId('person-remove-export')).toHaveAttribute(
			'href',
			/\/admin\/journals\/.+\/export/
		);

		await page.getByTestId('person-remove').click();
		await expect(page.getByTestId('person-removed-banner')).toBeVisible();

		await page.getByTestId('person-restore').click();
		await expect(page.getByTestId('person-removed-banner')).toHaveCount(0);
	} finally {
		await journaler.dispose();
	}
});
