import { expect, test, type Page } from '@playwright/test';
import { claimAsJournaler, warmShell, writeBody } from './journaler';
import { createJournaler, signInAsSteward, uniqueName } from './steward';
import type { LifeFact } from '../src/lib/api/facts';
import { strings } from '../src/lib/strings';

/**
 * The acceptance test for life facts and personalization, end to end in a real browser.
 *
 * Every piece has a unit test somewhere — the engine against `shared/template-cases.json` in
 * both languages, the composer's preview in jsdom, the fact service in pytest. What only this
 * spec can prove is the *join*: that four names a Steward typed on one screen become four
 * separate questions on an elder's screen, each about one person, with no `{` anywhere; and
 * that renaming one of those people afterwards leaves the already-queued questions exactly as
 * they were, which is the whole reason a prompt stores rendered text rather than a template.
 */

const SIBLINGS: readonly [string, number][] = [
	['Alan', 1938],
	['Ruth', 1944],
	['Peggy', 1947],
	['Tom', 1950]
];

/** The journal id, taken from the link the person page shows to its facts panel. */
async function journalIdFromPersonPage(page: Page): Promise<string> {
	const href = await page.getByTestId('person-facts-link').getAttribute('href');
	expect(href, 'the person page must link to their facts panel').not.toBeNull();
	return href!.split('/')[3] ?? '';
}

/** Add one row through the Steward's panel and wait until it is listed. */
async function addFact(page: Page, group: string, name: string, year?: number): Promise<void> {
	await page.getByTestId('admin-facts-add-group').selectOption(group);
	await page.getByTestId('admin-facts-add-name').fill(name);
	await page.getByTestId('admin-facts-add-year').fill(year === undefined ? '' : String(year));
	await page.getByTestId('admin-facts-add-submit').click();
	await expect(page.getByTestId('admin-fact-row').filter({ hasText: name })).toBeVisible();
}

/** The journaler's own life facts, read through the same pull the app uses. */
async function serverFacts(page: Page): Promise<LifeFact[]> {
	const response = await page.request.post('/api/sync/pull', { data: { cursor: 0, limit: 200 } });
	expect(response.ok(), await response.text()).toBe(true);
	return ((await response.json()) as { facts: LifeFact[] }).facts;
}

test('a steward fills facts, fans out a question, and the elder answers one', async ({
	browser,
	page
}) => {
	await signInAsSteward(page);
	const name = uniqueName('Fan');
	const claimUrl = await createJournaler(page, name);
	const journalId = await journalIdFromPersonPage(page);

	// 1. The two singleton facts every personalized question leans on.
	await page.getByTestId('person-facts-link').click();
	await expect(page).toHaveTitle(strings.titles.adminFacts);
	await addFact(page, 'self', name, 1942);
	await addFact(page, 'hometown', 'Dayton');

	// 2. Four siblings, deliberately out of birth order — the engine sorts them oldest first,
	// and the fan-out below has to come out in that order rather than in typing order.
	for (const [sibling, year] of [...SIBLINGS].reverse())
		await addFact(page, 'sibling', sibling, year);

	// 3. The composer previews the finished questions, by name, before anything is queued.
	await page.goto(`/admin/journals/${journalId}/prompts`);
	const template = `A memory of {each sibling}?`;
	await page.getByTestId('admin-prompt-composer-text').fill(template);
	await expect(page.getByTestId('admin-prompt-composer-preview-count')).toHaveText(
		strings.prompts.fanoutCount(4)
	);
	await expect(page.getByTestId('admin-prompt-composer-preview-item')).toHaveText(
		SIBLINGS.map(([sibling]) => `A memory of ${sibling}?`)
	);

	// 4. Submitting queues four questions, one per sibling, and not one of them shows a token.
	await page.getByTestId('admin-prompt-composer-submit').click();
	const queued = SIBLINGS.map(([sibling]) => `A memory of ${sibling}?`);
	await expect(page.getByTestId('admin-prompt-text')).toHaveText(queued);
	for (const text of await page.getByTestId('admin-prompt-text').allTextContents()) {
		expect(text, 'a queued question must never show a raw template token').not.toMatch(/[{}]/);
	}

	// 5. The elder arrives to all four. Landing on Home draws the first of them as today's
	// question, so it is offered rather than waiting — the other three are on their list.
	const journaler = await claimAsJournaler(browser, claimUrl, name);
	try {
		const app = journaler.page;
		await expect(app.getByTestId('todays-question-text')).toHaveText(queued[0]!);
		await app.getByTestId('tab-questions').click();
		await expect(app.getByTestId('question-text')).toHaveText(queued.slice(1));

		// 6. They answer the one about Ruth. The other three are all still theirs to answer.
		await app
			.getByTestId('question-row')
			.filter({ hasText: 'Ruth' })
			.getByTestId('question-answer')
			.click();
		await expect(app).toHaveURL(/\/write\?prompt=/);
		await expect(app.getByTestId('prompt-context')).toContainText('A memory of Ruth?');
		await writeBody(app, `Ruth and the back porch — ${uniqueName('ruth')}`);

		await app.getByTestId('tab-questions').click();
		await expect(app.getByTestId('question-text')).toHaveText(queued.slice(2));
		await app.getByTestId('tab-home').click();
		await expect(app.getByTestId('todays-question-text')).toHaveText(queued[0]!);

		// 7. The Steward renames Ruth. Already-queued questions are frozen text: re-fanning out
		// is an explicit action, never something a rename does behind an elder's back.
		await page.goto(`/admin/journals/${journalId}/facts`);
		await page
			.getByTestId('admin-fact-row')
			.filter({ hasText: 'Ruth' })
			.getByTestId('admin-fact-edit')
			.click();
		// Page-scoped from here: the row being edited shows inputs, so its *text* no longer
		// says "Ruth", and only one row is ever in edit mode.
		await page.getByTestId('admin-fact-edit-name').fill('Ruth Ann');
		await page.getByTestId('admin-fact-edit-save').click();
		await expect(page.getByTestId('admin-fact-row').filter({ hasText: 'Ruth Ann' })).toBeVisible();

		await page.goto(`/admin/journals/${journalId}/prompts`);
		await expect(page.getByTestId('admin-prompt-text').filter({ hasText: 'Ruth Ann' })).toHaveCount(
			0
		);
		await expect(
			page.getByTestId('admin-prompt-text').filter({ hasText: 'A memory of Ruth?' })
		).toHaveCount(1);
	} finally {
		await journaler.dispose();
	}
});

test('a journaler edits their own facts offline', async ({ browser, page }) => {
	// Same constraint as offline.spec.ts: `context.setOffline` plus service workers is not
	// reliable in WebKit under Playwright, and a flaky version of this is worse than none.
	test.skip(test.info().project.name !== 'desktop-chromium', 'context.setOffline needs Chromium');

	await signInAsSteward(page);
	const name = uniqueName('Solo');
	const claimUrl = await createJournaler(page, name);
	const journaler = await claimAsJournaler(browser, claimUrl, name);

	try {
		const app = journaler.page;
		await warmShell(app);
		await app.context().setOffline(true);

		// Reached from Settings, not a fifth tab.
		await app.getByTestId('settings-open').click();
		await app.getByTestId('settings-about-link').click();
		await expect(app).toHaveTitle(strings.titles.about);

		// Skip past the birth year — every slot is skippable, offline included.
		await app.getByTestId('fact-next').click();
		await expect(app.getByTestId('fact-slot-hometown')).toBeVisible();
		await app.getByTestId('fact-input-hometown').fill('Dayton');
		await app.getByTestId('fact-input-hometown').blur();
		await expect(app.getByTestId('fact-status')).toHaveText(strings.facts.saved);

		// Reload while STILL offline: the answer is in the mirror and the outbox, not in a tab.
		await app.reload();
		await expect(app.getByTestId('about-known-hometown')).toContainText('Dayton');

		// Reconnect, and it reaches the server with no tap from the writer.
		await app.context().setOffline(false);
		await expect
			.poll(
				async () => {
					const facts = await serverFacts(app);
					return facts.find((fact) => fact.role === 'hometown')?.name ?? null;
				},
				{ timeout: 30_000 }
			)
			.toBe('Dayton');
	} finally {
		await journaler.dispose();
	}
});
