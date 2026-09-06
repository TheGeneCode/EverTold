import type { Browser, Page } from '@playwright/test';
import { expect, test } from './fixtures';
import { claimJournalerOn, warmShell } from './journaler';
import { createJournaler, createViewerLink, signInAsSteward, uniqueName } from './steward';
import { aFamily, claimViewerOn, reloadUntil, type Family } from './viewer';
import { strings } from '../src/lib/strings';

/**
 * Phase 3: the Questions tab badge, proven end to end.
 *
 * The unit layer (`questionsBadge.test.ts`, `journalerShell.svelte.test.ts`) covers the
 * filter and the shell's wiring in isolation; this is the join — a question a Viewer types
 * in one browser context comes out as a badge on the Journaler's tab in another, the badge
 * clears with no request once the elder deals with it, and it survives having no signal at
 * all because it is read straight off the device's own mirror.
 */

/** A family, plus a family question already sitting in the Journaler's mirror. */
async function aFamilyWithWaitingQuestion(
	browser: Browser,
	page: Page,
	prefix: string
): Promise<{ family: Family; question: string }> {
	const family = await aFamily(browser, page, prefix);
	const reader = family.viewer.page;
	const question = `What was the house like, ${uniqueName('ask')}?`;

	await reader.goto('/ask');
	await reader.getByTestId('ask-composer-text').fill(question);
	await reader.getByTestId('ask-composer-submit').click();
	await expect(reader.getByTestId('ask-status')).toHaveText(strings.viewer.askSent);

	return { family, question };
}

test('a question from family badges the Questions tab', async ({ browser, page }) => {
	const { family, question } = await aFamilyWithWaitingQuestion(browser, page, 'BadgeOn');
	try {
		const app = family.journaler.page;
		// The badge is mirror-derived, so a reload is the sync cycle that lands it — the same
		// waiting rule every cross-context hand-off in this suite follows.
		const badge = await reloadUntil(app, '/home', (target) =>
			target.getByTestId('questions-badge')
		);
		await expect(badge).toHaveText('1');
		await expect(app.getByText(strings.journaler.questionsWaiting(1))).toHaveCount(1);

		// Confirms it really is that question waiting, not some other coincidence.
		await app.getByTestId('tab-questions').click();
		await expect(app.getByTestId('question-text').filter({ hasText: question })).toBeVisible();
	} finally {
		await family.dispose();
	}
});

test('answering clears the badge with no further request', async ({ browser, page }) => {
	const { family, question } = await aFamilyWithWaitingQuestion(browser, page, 'BadgeOff');
	try {
		const app = family.journaler.page;
		await reloadUntil(app, '/home', (target) => target.getByTestId('questions-badge'));
		await expect(app.getByTestId('questions-badge')).toHaveText('1');

		await app.getByTestId('tab-questions').click();
		const row = app.getByTestId('question-row').filter({ hasText: question });
		await row.getByTestId('question-answer').click();
		await expect(app).toHaveURL(/\/write\?prompt=/);

		await app.getByTestId('entry-body').fill(`The house was full of light — ${uniqueName('a')}`);
		await expect(app.getByTestId('save-status')).toHaveText(strings.editor.savedShared);

		// The layout survives navigation within the group, so this is the same badge instance —
		// no reload, no extra tap. It clears once the answer's own sync tick lands, which is what
		// drives `refreshWaiting()`, not a request made on the badge's behalf.
		await expect(app.getByTestId('questions-badge')).toHaveCount(0, { timeout: 20_000 });
	} finally {
		await family.dispose();
	}
});

test('the badge survives an offline relaunch', async ({ browser, page }) => {
	// Same constraint as offline.spec.ts: `context.setOffline` is not reliable in WebKit under
	// Playwright.
	test.skip(test.info().project.name !== 'desktop-chromium', 'context.setOffline needs Chromium');

	const { family } = await aFamilyWithWaitingQuestion(browser, page, 'BadgeOff2');
	try {
		const app = family.journaler.page;
		await warmShell(app);
		await reloadUntil(app, '/home', (target) => target.getByTestId('questions-badge'));
		await expect(app.getByTestId('questions-badge')).toHaveText('1');

		await app.context().setOffline(true);
		await app.reload();

		// The mirror-derived guarantee: no signal at all, and the badge still knows.
		await expect(app.getByTestId('questions-badge')).toHaveText('1');
		await expect(app.getByTestId('boot-error')).toHaveCount(0);
	} finally {
		await family.dispose();
	}
});

test('the tab bar still fits with the badge at 200% font scale', async ({ browser, page }) => {
	// A fresh context built by hand rather than `newScaledContext`: this spec does not run under
	// the `iphone-200pct` project (`playwright.config.ts` restricts that project to the audit
	// specs), so the scale has to be applied here, at the exact width — 390px — and multiplier
	// that `docs/UX-AUDIT.md` finding 2 was reported at.
	const context = await browser.newContext({ viewport: { width: 390, height: 844 } });
	await context.addInitScript(() => {
		const apply = (): void => {
			document.documentElement.style.fontSize = '200%';
		};
		if (document.documentElement) apply();
		document.addEventListener('DOMContentLoaded', apply);
	});
	const app = await context.newPage();

	await signInAsSteward(page);
	const name = uniqueName('Scale200');
	const claimUrl = await createJournaler(page, name);
	await claimJournalerOn(app, claimUrl, name);

	// A second identity needs its own cookie jar, the same rule every other spec in this suite
	// follows — a plain second tab in `context` would overwrite the Journaler's session cookie.
	const viewerContext = await browser.newContext();
	try {
		const readerPage = await viewerContext.newPage();
		// `createViewerLink` reads the journal picker, which only exists on `/admin` —
		// `createJournaler` above left the Steward's page on the new person's own page.
		await page.goto('/admin');
		const readerClaimUrl = await createViewerLink(page, uniqueName('Scale200Rd'), name);
		await claimViewerOn(readerPage, readerClaimUrl);

		await readerPage.goto('/ask');
		await readerPage
			.getByTestId('ask-composer-text')
			.fill(`A question at scale — ${uniqueName('q')}`);
		await readerPage.getByTestId('ask-composer-submit').click();
		await expect(readerPage.getByTestId('ask-status')).toHaveText(strings.viewer.askSent);

		await reloadUntil(app, '/home', (target) => target.getByTestId('questions-badge'));
		await expect(app.getByTestId('questions-badge')).toBeVisible();

		// Every tab stays inside the viewport, nothing sits on top of it, and <main> reserves at
		// least as much room as the (now two-row, badge-carrying) bar actually takes — the exact
		// shape of the blocker `docs/UX-AUDIT.md` finding 2 found broken.
		const problems = await app.evaluate(() => {
			const found: string[] = [];
			const viewportWidth = document.documentElement.clientWidth;
			const viewportHeight = document.documentElement.clientHeight;
			const tabs = Array.from(document.querySelectorAll<HTMLElement>('[data-testid^="tab-"]'));
			for (const tab of tabs) {
				const id = tab.getAttribute('data-testid') ?? 'tab';
				const box = tab.getBoundingClientRect();
				if (box.left < -1 || box.right > viewportWidth + 1) found.push(`${id}: out of width`);
				if (box.top < -1 || box.bottom > viewportHeight + 1) found.push(`${id}: out of height`);
				const hit = document.elementFromPoint(box.left + box.width / 2, box.top + box.height / 2);
				if (!hit || !tab.contains(hit)) found.push(`${id}: covered`);
			}
			const main = document.querySelector('main');
			const bar = tabs[0]?.closest('div');
			if (main && bar) {
				const reserved = Number.parseFloat(getComputedStyle(main).paddingBottom);
				const barHeight = bar.getBoundingClientRect().height;
				if (reserved + 1 < barHeight)
					found.push(`main reserves ${reserved}px for a ${barHeight}px bar`);
			}
			return found;
		});
		expect(problems).toEqual([]);
	} finally {
		await viewerContext.close();
		await context.close();
	}
});
