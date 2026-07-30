import AxeBuilder from '@axe-core/playwright';
import { expect, test, type Page } from '@playwright/test';
import { signInAsNewJournaler, writeBody } from './journaler';
import { createJournaler, signInAsSteward, uniqueName } from './steward';
import { strings } from '../src/lib/strings';

/**
 * UX-PRINCIPLES §21: the core screens pass axe, and a regression fails the suite.
 *
 * Filtered to serious and critical impact deliberately. Asserting zero violations at every
 * impact level makes the gate noisy enough that people start switching it off; serious and
 * critical is the band where an elder genuinely cannot use the screen.
 */
async function scan(page: Page): Promise<string[]> {
	const results = await new AxeBuilder({ page })
		.withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'])
		.analyze();

	return results.violations
		.filter((violation) => violation.impact === 'serious' || violation.impact === 'critical')
		.map(
			(violation) =>
				`${violation.id} (${violation.impact}): ${violation.nodes
					.map((node) => node.target.join(' '))
					.join(', ')}`
		);
}

// One Journaler for every screen state: creating ten would spend ten claim links and ten
// sign-ins from the shared rate-limit bucket to prove the same thing.
test('every journaler screen passes axe', async ({ browser, page }) => {
	const journaler = await signInAsNewJournaler(browser, page, 'Axe');
	try {
		const app = journaler.page;

		await expect(app.getByTestId('question-slot')).toBeVisible();
		expect(await scan(app), 'home').toEqual([]);

		// The pile screen carries the app's only free-text form outside the editor, so its
		// label/control pairing is worth a sweep of its own.
		await app.getByTestId('tab-questions').click();
		await expect(app.getByTestId('questions-composer')).toBeVisible();
		expect(await scan(app), 'my questions').toEqual([]);

		await app.getByTestId('tab-journal').click();
		await expect(app.getByTestId('journal-empty')).toBeVisible();
		expect(await scan(app), 'journal (empty)').toEqual([]);

		await app.getByTestId('tab-write').click();
		await expect(app.getByTestId('entry-editor')).toBeVisible();
		expect(await scan(app), 'write (empty)').toEqual([]);

		await writeBody(app, `An afternoon I keep coming back to, ${uniqueName('axe')}.`);
		// The era mode is the densest control in the app: a radio group plus a labelled button
		// group whose selection is carried by aria-pressed alone.
		await app.getByTestId('memory-date-mode-era').check();
		await expect(app.getByTestId('memory-date-era-option').first()).toBeVisible();
		expect(await scan(app), 'write (era picker open)').toEqual([]);

		await app.getByTestId('entry-save').click();
		await expect(app.getByTestId('save-confirmation')).toHaveText(strings.publish.confirmShared);
		expect(await scan(app), 'save confirmation').toEqual([]);

		await app.getByTestId('visibility-choose').click();
		await expect(app.getByTestId('visibility-dialog')).toBeVisible();
		expect(await scan(app), 'visibility dialog').toEqual([]);
		await app.getByTestId('visibility-done').click();

		await app.getByTestId('tab-journal').click();
		await expect(app.getByTestId('journal-entry')).toHaveCount(1);
		expect(await scan(app), 'journal (one entry)').toEqual([]);

		await app.getByRole('link', { name: strings.journal.open }).click();
		await expect(app.getByTestId('entry-read')).toBeVisible();
		expect(await scan(app), 'entry read view').toEqual([]);

		// A dialog is where focus-trap and labelling violations hide.
		await app.getByTestId('settings-open').click();
		await expect(app.getByTestId('settings-sheet')).toBeVisible();
		expect(await scan(app), 'settings sheet').toEqual([]);

		await app.getByTestId('settings-trash-link').click();
		await expect(app.getByRole('heading', { level: 1 })).toHaveText(strings.journal.trashTitle);
		expect(await scan(app), 'settings trash view').toEqual([]);

		// The guided facts form is the app's only multi-step flow, and the one screen where a
		// label/control pairing failing would leave an elder typing into an unnamed box.
		await app.getByTestId('settings-open').click();
		await app.getByTestId('settings-about-link').click();
		await expect(app.getByTestId('fact-slot-birth')).toBeVisible();
		expect(await scan(app), 'about you (first card)').toEqual([]);

		await app.getByTestId('fact-next').click();
		await app.getByTestId('fact-next').click();
		await app.getByTestId('fact-next').click();
		await expect(app.getByTestId('fact-add-another')).toBeVisible();
		expect(await scan(app), 'about you (repeating card)').toEqual([]);
	} finally {
		await journaler.dispose();
	}
});

/**
 * The Steward's facts panel: a table of live controls, a select, and a two-step destructive
 * action — the densest admin screen in the app, and the one an axe regression would hide in.
 */
test('the steward facts panel passes axe', async ({ page }) => {
	await signInAsSteward(page);
	await createJournaler(page, uniqueName('AxeS'));
	await page.getByTestId('person-facts-link').click();

	await expect(page.getByTestId('admin-facts-add')).toBeVisible();
	expect(await scan(page), 'admin facts (empty)').toEqual([]);

	await page.getByTestId('admin-facts-add-group').selectOption('sibling');
	await page.getByTestId('admin-facts-add-name').fill('Alan');
	await page.getByTestId('admin-facts-add-submit').click();
	await expect(page.getByTestId('admin-fact-row')).toHaveCount(1);
	expect(await scan(page), 'admin facts (one row)').toEqual([]);

	await page.getByTestId('admin-fact-remove').click();
	await expect(page.getByTestId('admin-fact-remove-confirm')).toBeVisible();
	expect(await scan(page), 'admin facts (remove confirm)').toEqual([]);
});

/**
 * The two mechanical rules axe cannot check, asserted where they actually bite: a real phone
 * viewport. Both are elder-first invariants rather than WCAG rules, which is why they live
 * here rather than in the sweep above.
 */
test('the phone layout keeps its touch targets and its non-zooming type', async ({
	browser,
	page
}) => {
	test.skip(test.info().project.name !== 'mobile-iphone', 'iPhone viewport only');

	const journaler = await signInAsNewJournaler(browser, page, 'Touch');
	try {
		const app = journaler.page;

		// UX-PRINCIPLES §4: every bottom tab is a full-size target.
		const tabs = app.locator('[data-testid^="tab-"]');
		await expect(tabs).toHaveCount(4);
		for (const tab of await tabs.all()) {
			const box = await tab.boundingBox();
			expect(box, 'every tab must be laid out').not.toBeNull();
			expect(box!.height).toBeGreaterThanOrEqual(48);
		}

		// Below 16px iOS Safari zooms the viewport when the field takes focus, and the writer
		// loses their place mid-sentence.
		await app.getByTestId('tab-write').click();
		const fontSize = await app
			.getByTestId('entry-body')
			.evaluate((element) => getComputedStyle(element).fontSize);
		expect(Number.parseFloat(fontSize)).toBeGreaterThanOrEqual(16);
	} finally {
		await journaler.dispose();
	}
});
