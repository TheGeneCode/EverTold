import { expect, test } from '@playwright/test';
import { signInAsNewJournaler, writeBody } from './journaler';
import { createJournaler, signInAsSteward, uniqueName } from './steward';
import { strings } from '../src/lib/strings';

/**
 * WCAG 2.4.2 needs more than "a <title> tag exists". Axe's `document-title` rule (relied on by
 * `e2e/a11y.spec.ts`) only checks for a non-empty title — it would pass just as happily if every
 * screen showed the same stale string, or if a reactive `<svelte:head>` update quietly failed to
 * fire on a client-side SPA navigation. Every screen in `e2e/a11y.spec.ts` is reached by an
 * in-app tap, not a hard reload, so this is the one place that pins the *exact* text per screen —
 * including `/journal`, whose title depends on a query param rather than the path, which is the
 * one case a route-keyed fallback would get wrong.
 */

test('journaler screens set the correct document title through SPA navigation', async ({
	browser,
	page
}) => {
	const journaler = await signInAsNewJournaler(browser, page, 'Title');
	try {
		const app = journaler.page;

		await expect(app).toHaveTitle(strings.titles.home);

		await app.getByTestId('tab-questions').click();
		await expect(app).toHaveTitle(strings.titles.questions);

		await app.getByTestId('tab-write').click();
		await expect(app).toHaveTitle(strings.titles.write);

		await writeBody(app, `Checking the tab title, ${uniqueName('title')}.`);

		await app.getByTestId('tab-journal').click();
		await expect(app).toHaveTitle(strings.titles.journal);

		// Same route as above, only the `view` query param changed — the title has to follow
		// that, not the pathname, which is exactly the case a naive route-keyed title map misses.
		await app.getByTestId('settings-open').click();
		await app.getByTestId('settings-about-link').click();
		await expect(app).toHaveTitle(strings.titles.about);

		await app.getByTestId('tab-journal').click();
		await app.getByTestId('settings-open').click();
		await app.getByTestId('settings-trash-link').click();
		await expect(app).toHaveTitle(strings.titles.trash);

		await app.getByTestId('tab-journal').click();
		await expect(app).toHaveTitle(strings.titles.journal);

		await app.getByRole('link', { name: strings.journal.open }).click();
		await expect(app).toHaveTitle(strings.titles.entry);

		await app.getByTestId('entry-edit-link').click();
		await expect(app).toHaveTitle(strings.titles.entryEdit);
	} finally {
		await journaler.dispose();
	}
});

test('steward, admin, and claim screens set the correct document title', async ({
	browser,
	page
}) => {
	await page.goto('/login');
	await expect(page).toHaveTitle(strings.titles.login);

	await signInAsSteward(page);
	await expect(page).toHaveTitle(strings.titles.admin);

	await page.goto('/admin/audiences');
	await expect(page).toHaveTitle(strings.titles.groups);

	await page.goto('/admin');
	const claimUrl = await createJournaler(page, uniqueName('Ttl'));
	await expect(page).toHaveTitle(strings.titles.person);

	await page.getByTestId('person-facts-link').click();
	await expect(page).toHaveTitle(strings.titles.adminFacts);

	// The claim link is opened in a fresh context, same as every journaler spec — one cookie
	// jar cannot hold both the Steward's session and a claim in progress.
	const context = await browser.newContext();
	const joinPage = await context.newPage();
	try {
		await joinPage.goto(claimUrl);
		await expect(joinPage).toHaveTitle(strings.titles.join);
	} finally {
		await context.close();
	}
});
