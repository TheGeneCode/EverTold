import { expect, test } from '@playwright/test';
import { signInAsNewJournaler, writeBody } from './journaler';
import { strings } from '../src/lib/strings';

/**
 * Phase 6: Home surfaces today's question and answering it links the resulting entry.
 *
 * Every reservoir draw is deterministic (category rotation + lowest reservoir id within the
 * chosen category, `prompts/service.py::draw_reservoir`), so "the text changed" assertions
 * below are not a race against randomness — a fresh journal always gets a real question online
 * (`load_reservoir` seeds the reservoir at app startup), and skip/snooze/shuffle always land a
 * different category than the one just shown.
 */

test("home surfaces today's question as the one primary action", async ({ browser, page }) => {
	const journaler = await signInAsNewJournaler(browser, page, 'Today');
	try {
		const app = journaler.page;
		const question = app.getByTestId('todays-question-text');

		await expect(question).toBeVisible();
		await expect(question).not.toHaveText('');
		await expect(app.getByTestId('todays-question-answer')).toHaveText(strings.prompts.answerIt);
	} finally {
		await journaler.dispose();
	}
});

test('answering from Home links the entry and the question stops being offered', async ({
	browser,
	page
}) => {
	const journaler = await signInAsNewJournaler(browser, page, 'Answer');
	try {
		const app = journaler.page;
		const questionText = await app.getByTestId('todays-question-text').textContent();

		await app.getByTestId('todays-question-answer').click();
		await expect(app).toHaveURL(/\/write\?prompt=/);
		await expect(app.getByTestId('prompt-context')).toContainText(questionText ?? '');

		await writeBody(app, `An answer about ${questionText ?? 'the question'}`);

		// Home draws again on arrival (mirror-first, online fallback): the same question must
		// not come back, because the entry's create op already marked it answered server-side.
		await app.getByTestId('tab-home').click();
		const nextQuestion = app.getByTestId('todays-question-text');
		await expect(nextQuestion).toBeVisible();
		await expect(nextQuestion).not.toHaveText(questionText ?? '');
	} finally {
		await journaler.dispose();
	}
});

test('a different question replaces the current one', async ({ browser, page }) => {
	const journaler = await signInAsNewJournaler(browser, page, 'Shuffle');
	try {
		const app = journaler.page;
		const original = await app.getByTestId('todays-question-text').textContent();

		await app.getByTestId('todays-question-shuffle').click();

		const question = app.getByTestId('todays-question-text');
		await expect(question).toBeVisible();
		await expect(question).not.toHaveText(original ?? '');
	} finally {
		await journaler.dispose();
	}
});

test('skip and save-for-later both advance the question with no blocking dialog', async ({
	browser,
	page
}) => {
	const journaler = await signInAsNewJournaler(browser, page, 'Skip');
	try {
		const app = journaler.page;
		// §11/§13: neither action may ever raise a native confirm/alert.
		const dialogs: string[] = [];
		app.on('dialog', (dialog) => dialogs.push(dialog.message()));

		const first = await app.getByTestId('todays-question-text').textContent();
		await app.getByTestId('todays-question-skip').click();
		const afterSkip = app.getByTestId('todays-question-text');
		await expect(afterSkip).toBeVisible();
		await expect(afterSkip).not.toHaveText(first ?? '');

		const second = await afterSkip.textContent();
		await app.getByTestId('todays-question-snooze').click();
		const afterSnooze = app.getByTestId('todays-question-text');
		await expect(afterSnooze).toBeVisible();
		await expect(afterSnooze).not.toHaveText(second ?? '');

		expect(dialogs).toEqual([]);
	} finally {
		await journaler.dispose();
	}
});
