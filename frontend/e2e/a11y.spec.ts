import AxeBuilder from '@axe-core/playwright';
import { expect, test, type Page } from '@playwright/test';
import { signInAsNewJournaler, writeBody } from './journaler';
import { createJournaler, signInAsSteward, uniqueName } from './steward';
import { aFamily, answerPileQuestion, reloadUntil } from './viewer';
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

		// A query already run, so the results, the group heading, and the <mark> elements
		// are all in the DOM when axe runs — an empty search box would scan almost nothing.
		await app.goto('/find');
		await app.getByTestId('search-input').fill('afternoon');
		await app.getByTestId('search-submit').click();
		await expect(app.getByTestId('search-hit')).toHaveCount(1);
		expect(await scan(app), 'find (journaler search results)').toEqual([]);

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
 * §21's gate is "core screens", and the Viewer's screens are now core — so they are swept
 * here rather than in a file of their own.
 *
 * One Viewer for every state, for the same reason the Journaler sweep uses one Journaler. The
 * order is load-bearing: the empty feed can only be scanned before anything has been published
 * to it, so it comes first and the family is then built up around the same reader.
 *
 * One state on the plan's list is deliberately missing: the journal switcher, which renders
 * only for a Viewer who can read two journals. Nothing in the product can produce one — a
 * Viewer's grant is created with their person (`create_viewer`, one journal), reissuing a link
 * copies the grant payload it already had, and there is no endpoint that adds a second. When a
 * surface for that lands, its scan belongs here.
 */
test('every viewer screen passes axe', async ({ browser, page }) => {
	// Three identities, a full question round trip, and eight axe scans in one test. Alone it
	// finishes well inside the default budget; sharing eight workers with the rest of the suite
	// it does not, and a timeout here would read as an accessibility regression.
	test.slow();

	const family = await aFamily(browser, page, 'AxeV');
	const { journaler: writer, viewer: reader, journalerName } = family;
	const app = reader.page;
	try {
		// Empty first: publishing anything makes this state unreachable for this reader, and the
		// empty state is markup of its own (a heading, a line of guidance, and a call to action).
		await expect(app.getByTestId('feed-empty')).toBeVisible();
		expect(await scan(app), 'feed (empty)').toEqual([]);

		await app.getByTestId('tab-ask').click();
		await expect(app.getByTestId('asks-empty')).toBeVisible();
		expect(await scan(app), 'ask (nothing asked yet)').toEqual([]);

		// A free-standing question, so the answer that follows carries a sparking question the
		// reading view will render as context.
		const question = `What did the house smell like, ${uniqueName('axeq')}?`;
		await app.getByTestId('ask-composer-text').fill(question);
		await app.getByTestId('ask-composer-submit').click();
		await expect(app.getByTestId('ask-status')).toHaveText(strings.viewer.askSent);

		const answerTitle = `Bread and coal — ${uniqueName('axea')}`;
		await reloadUntil(writer.page, '/questions', (target) =>
			target.getByTestId('question-row').filter({ hasText: question })
		);
		await answerPileQuestion(
			writer.page,
			question,
			answerTitle,
			'Bread on a Tuesday and coal the rest of the week.'
		);

		const feedRow = await reloadUntil(app, '/feed', (target) =>
			target.getByTestId('feed-item').filter({ hasText: answerTitle })
		);
		expect(await scan(app), 'feed (populated)').toEqual([]);

		await app.getByTestId('tab-journal').click();
		await expect(app.getByTestId('viewer-journal-list')).toBeVisible();
		expect(await scan(app), 'one journal').toEqual([]);

		// The reading view *with* the sparking-question line: an extra block above the heading,
		// and the one arrangement where a heading-order violation could appear.
		await app.goto('/feed');
		await feedRow.click();
		await expect(app.getByTestId('viewer-entry-sparked')).toBeVisible();
		expect(await scan(app), 'reading view (sparked by a question)').toEqual([]);

		await app.getByTestId('viewer-entry-ask').click();
		await expect(app.getByTestId('viewer-followup-text')).toBeVisible();
		expect(await scan(app), 'reading view (follow-up composer open)').toEqual([]);

		await app.getByTestId('tab-ask').click();
		await expect(app.getByTestId('asks-list')).toBeVisible();
		expect(await scan(app), 'ask (questions asked)').toEqual([]);

		// A query already run, so the results, the group heading, and the <mark> elements are
		// all in the DOM when axe runs — an empty search box would scan almost nothing.
		await app.goto('/search');
		await app.getByTestId('search-input').fill('bread');
		await app.getByTestId('search-submit').click();
		await expect(app.getByTestId('search-hit')).toHaveCount(1);
		expect(await scan(app), 'search (viewer search results)').toEqual([]);

		// A <dialog> is where focus-trap and labelling failures actually live, so it is scanned
		// open rather than closed — closed it is markup nobody can reach.
		await expect(app.getByTestId('bell-count')).toHaveText('1');
		await app.getByTestId('bell-open').click();
		await expect(app.getByTestId('bell-item')).toHaveCount(1);
		expect(await scan(app), 'notification bell (open)').toEqual([]);

		// The header carries the writer's name in the tab label; if that ever stopped rendering
		// the sweep above would still pass against a shell missing its main navigation.
		await expect(app.getByTestId('tab-journal')).toContainText(journalerName);
	} finally {
		await family.dispose();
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

/**
 * Both screens a signed-out deep link can land on, phase 7's addition to the public-paths
 * list. Neither needs a real session or a real token: `/needs-link` renders from nothing but
 * the help-contact fetch, and an unknown unsubscribe token still reaches the same "done" markup
 * a real one would (`unsubscribe.py` never distinguishes the two — see its own docstring).
 */
test('the signed-out deep-link screens pass axe', async ({ page }) => {
	await page.goto('/needs-link');
	await expect(page.getByTestId('needs-link')).toBeVisible();
	expect(await scan(page), 'needs-link').toEqual([]);

	await page.goto('/unsubscribe?kind=all#not-a-real-token');
	await expect(page.getByTestId('unsubscribe-done')).toBeVisible();
	expect(await scan(page), 'unsubscribe (done)').toEqual([]);
});
