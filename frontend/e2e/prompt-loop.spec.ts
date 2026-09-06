import type { Page } from '@playwright/test';
import { expect, test } from './fixtures';
import { claimAsJournaler, signInAsNewJournaler, writeBody } from './journaler';
import { STEWARD_NAME, createJournaler, signInAsSteward, uniqueName } from './steward';
import type { Entry } from '../src/lib/api/entries';
import type { Prompt } from '../src/lib/api/prompts';
import { strings } from '../src/lib/strings';

/**
 * Phase 7's acceptance test: the whole question loop, end to end, in a real browser.
 *
 * The pieces are covered in isolation elsewhere — `journaler-prompts.spec.ts` for Home's
 * card, `offline.spec.ts` for the outbox — so what these specs are for is the *joins*: that a
 * question drawn on Home becomes an entry that is actually linked to it on the server, that
 * the same journey survives having no connection, and that a question a Steward writes into
 * someone else's journal comes out the other end on the elder's screen in the right order.
 *
 * Every reservoir draw is deterministic (category rotation, then lowest reservoir id within
 * the chosen category — `prompts/service.py::draw_reservoir`), so "the question changed"
 * assertions are not a race against randomness.
 */

interface ServerState {
	entries: Entry[];
	prompts: Prompt[];
}

/**
 * What the *server* holds for this person, read through the same pull the app uses.
 *
 * `page.request` rides the page's own cookie jar, so this is the signed-in journaler asking —
 * and `cursor: 0` is the full re-mirror the disposable-mirror design already relies on being
 * cheap. Asserting against this rather than against the screen is what makes "it reached the
 * server" a real claim instead of a claim about IndexedDB.
 */
async function serverState(page: Page): Promise<ServerState> {
	let response: Awaited<ReturnType<Page['request']['post']>>;
	try {
		response = await page.request.post('/api/sync/pull', { data: { cursor: 0, limit: 200 } });
	} catch {
		// `expect.poll()` only retries a failed assertion, not a thrown error from its own
		// polling callback — so a one-shot transport hiccup (e.g. the connection settling right
		// after `context().setOffline(false)`) must not escape as an exception, or it fails the
		// whole poll instead of being retried on the next tick. Returning empty state here just
		// makes this attempt not match yet; a genuine, persistent failure still times out below.
		return { entries: [], prompts: [] };
	}
	expect(response.ok(), await response.text()).toBe(true);
	return (await response.json()) as ServerState;
}

/** The prompt id the "Answer it" link put in the query string. */
function linkedPromptId(page: Page): string {
	return new URL(page.url()).searchParams.get('prompt') ?? '';
}

test('the whole loop: a question becomes an entry linked to it, and Home moves on', async ({
	browser,
	page
}) => {
	const journaler = await signInAsNewJournaler(browser, page, 'Loop');
	try {
		const app = journaler.page;

		// 1. Home offers a real question.
		const question = await app.getByTestId('todays-question-text').textContent();
		expect(question).not.toBe('');

		// 2. Answering opens the editor already carrying the question as context.
		await app.getByTestId('todays-question-answer').click();
		await expect(app).toHaveURL(/\/write\?prompt=/);
		const promptId = linkedPromptId(app);
		expect(promptId).not.toBe('');
		await expect(app.getByTestId('prompt-context')).toContainText(question ?? '');

		// 3. Autosave carries it all the way to the server.
		const body = `The kitchen table and everything said around it — ${uniqueName('loop')}`;
		await writeBody(app, body);

		// 4. The entry is in My Journal...
		await app.getByTestId('tab-journal').click();
		await expect(app.getByTestId('journal-entry')).toHaveCount(1);
		await expect(app.getByTestId('journal-entry')).toContainText(body);

		// ...and the *server* agrees it answers that question. The screen alone cannot prove
		// this: `answered_prompt_id` is never rendered, and the prompt flips to `answered` in
		// the same transaction as the entry create (ARCHITECTURE.md D7).
		await expect
			.poll(
				async () => {
					const state = await serverState(app);
					const entry = state.entries.find((row) => row.body === body);
					const prompt = state.prompts.find((row) => row.id === promptId);
					return { linked: entry?.answered_prompt_id, state: prompt?.state };
				},
				{ timeout: 20_000 }
			)
			.toEqual({ linked: promptId, state: 'answered' });

		// 5. Home does not offer the answered question again, and "a different question" moves
		// on from whatever replaced it.
		await app.getByTestId('tab-home').click();
		const next = app.getByTestId('todays-question-text');
		await expect(next).toBeVisible();
		await expect(next).not.toHaveText(question ?? '');

		const replacement = await next.textContent();
		await app.getByTestId('todays-question-shuffle').click();
		await expect(next).toBeVisible();
		await expect(next).not.toHaveText(replacement ?? '');
	} finally {
		await journaler.dispose();
	}
});

test('the same loop with no connection: saved on the device, then both halves reach the server', async ({
	browser,
	page
}) => {
	// Same constraint as offline.spec.ts: `context.setOffline` is not reliable in WebKit under
	// Playwright, and a flaky version of this spec is worse than no spec at all.
	test.skip(test.info().project.name !== 'desktop-chromium', 'context.setOffline needs Chromium');

	const journaler = await signInAsNewJournaler(browser, page, 'Air');
	try {
		const app = journaler.page;

		// Take the question while there is still a connection — offline, an empty mirror has
		// nothing to offer and nothing to draw.
		const question = await app.getByTestId('todays-question-text').textContent();
		expect(question).not.toBe('');

		await app.context().setOffline(true);

		await app.getByTestId('todays-question-answer').click();
		await expect(app).toHaveURL(/\/write\?prompt=/);
		const promptId = linkedPromptId(app);
		await expect(app.getByTestId('prompt-context')).toContainText(question ?? '');

		// §13: offline the chip tells the truth — on this device, not yet with the family.
		const body = `Written in a tunnel — ${uniqueName('tunnel')}`;
		await app.getByTestId('entry-body').fill(body);
		await expect(app.getByTestId('save-status')).toHaveText(strings.editor.savedLocally);

		// Home has moved on with no server round trip: the mirror already knows this question
		// was answered, and offline there is nothing left to draw.
		await app.getByTestId('tab-home').click();
		await expect(app.getByTestId('todays-question-empty')).toBeVisible();

		// Reconnect. Both halves — the entry and the question's `answered` state — have to land,
		// and neither is something the elder was ever asked to do anything about.
		await app.context().setOffline(false);
		await expect
			.poll(
				async () => {
					const state = await serverState(app);
					const entry = state.entries.find((row) => row.body === body);
					const prompt = state.prompts.find((row) => row.id === promptId);
					return { linked: entry?.answered_prompt_id, state: prompt?.state };
				},
				{ timeout: 30_000 }
			)
			.toEqual({ linked: promptId, state: 'answered' });
	} finally {
		await journaler.dispose();
	}
});

test('a Steward curates the pile and the elder gets it in that order', async ({
	browser,
	page
}) => {
	await signInAsSteward(page);
	const name = uniqueName('Pile');
	const claimUrl = await createJournaler(page, name);

	// `createJournaler` leaves the Steward on the person page, which is where the pile lives.
	await page.getByTestId('person-prompts-link').click();
	await expect(page).toHaveTitle(strings.titles.adminPrompts);

	const questions = ['Retire me?', 'Stays waiting?', 'Comes first?'].map(
		(text) => `${text} (${uniqueName('q')})`
	);
	for (const text of questions) {
		await page.getByTestId('admin-prompt-composer-text').fill(text);
		await page.getByTestId('admin-prompt-composer-submit').click();
		await expect(page.getByTestId('admin-prompt-text').filter({ hasText: text })).toBeVisible();
	}
	await expect(page.getByTestId('admin-prompt-text')).toHaveText(questions);

	// Move the third question up one place: composing appends to the bottom, so promoting is
	// the ordinary curation move.
	await page.getByTestId('admin-prompt-row').nth(2).getByTestId('admin-prompt-up').click();
	await expect(page.getByTestId('admin-prompt-text')).toHaveText([
		questions[0],
		questions[2],
		questions[1]
	]);

	// Retiring is two taps with the consequence spelled out in between — soft delete, permanent trash.
	const retiring = page.getByTestId('admin-prompt-row').nth(0);
	await retiring.getByTestId('admin-prompt-retire').click();
	await expect(retiring.getByTestId('admin-prompt-retire-confirm')).toBeVisible();
	await retiring.getByTestId('admin-prompt-retire-yes').click();
	await expect(page.getByTestId('admin-prompt-text')).toHaveText([questions[2], questions[1]]);

	await page.getByTestId('cadence-daily').check();
	await page.getByTestId('cadence-save').click();
	await expect(page.getByTestId('cadence-saved')).toBeVisible();

	// Now the elder arrives. A custom question outranks anything from the library, so the one
	// promoted to the front is the one Home offers first.
	const journaler = await claimAsJournaler(browser, claimUrl, name);
	try {
		const app = journaler.page;
		await expect(app.getByTestId('todays-question-text')).toHaveText(questions[2]);

		// The remaining question is on their own list, credited to the person who wrote it rather
		// than to the library — and the retired one is nowhere.
		await app.getByTestId('tab-questions').click();
		await expect(app.getByTestId('question-text')).toHaveText([questions[1]]);
		await expect(app.getByTestId('question-attribution')).toHaveText([
			strings.prompts.fromPerson(STEWARD_NAME)
		]);
		await expect(app.getByTestId('question-text').filter({ hasText: questions[0] })).toHaveCount(0);

		// And it is answerable from there, the same as from Home.
		await app.getByTestId('question-answer').click();
		await expect(app).toHaveURL(/\/write\?prompt=/);
		await expect(app.getByTestId('prompt-context')).toContainText(questions[1]);
	} finally {
		await journaler.dispose();
	}
});

test('a Journaler writes their own question and it lands on their list', async ({
	browser,
	page
}) => {
	const journaler = await signInAsNewJournaler(browser, page, 'Own');
	try {
		const app = journaler.page;
		const mine = `Something I want to be asked — ${uniqueName('mine')}`;

		await app.getByTestId('tab-questions').click();
		await expect(app.getByTestId('questions-composer')).toBeVisible();

		await app.getByTestId('questions-composer-text').fill(mine);
		await app.getByTestId('questions-composer-submit').click();

		// Optimistic: it is on the list from the mirror write, before any push settles.
		await expect(app.getByTestId('question-text').filter({ hasText: mine })).toBeVisible();
		await expect(app.getByTestId('questions-composer-text')).toHaveValue('');

		// And it really reached the server as a custom question in their own pile.
		await expect
			.poll(
				async () => {
					const state = await serverState(app);
					const prompt = state.prompts.find((row) => row.rendered_text === mine);
					return prompt === undefined ? null : { source: prompt.source, state: prompt.state };
				},
				{ timeout: 20_000 }
			)
			.toEqual({ source: 'custom', state: 'pile' });
	} finally {
		await journaler.dispose();
	}
});
