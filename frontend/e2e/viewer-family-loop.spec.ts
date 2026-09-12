import { expect, test } from './fixtures';
import { uniqueName } from './steward';
import { aFamily, answerPileQuestion, askFollowUp, publishEntry, reloadUntil } from './viewer';
import { strings } from '../src/lib/strings';

/**
 * The MVP milestone, proven end to end in real browsers: Grandma publishes, the family reads
 * it and asks a follow-up, Grandma's pile shows who asked, she answers, and the asker is told.
 *
 * Six phases built the pieces and each was tested at its own layer. What this spec is for is
 * the *joins* — that a question typed in one browser context comes out attributed in another,
 * that the answer written there is announced back, and that every hand-off happens without
 * anybody being asked to do anything about it.
 *
 * Waiting rules, stated here so they are not "fixed" into sleeps later:
 *
 * * every hand-off waits on a UI signal (`expect(locator).toBeVisible()`), never a
 *   `waitForTimeout`;
 * * where the receiving side needs a sync cycle, one is triggered the way the app triggers it
 *   — a fresh load (`reloadUntil`) — because the mirror-backed screens read once per mount;
 * * all copy comes from `strings`, never hard-coded, so a rewording fails the test that
 *   asserts the wording rather than silently passing.
 */
test('the family loop closes', async ({ browser, page }) => {
	// Three browser contexts and four sync round trips between them. The default per-test budget
	// covers it comfortably in isolation but not while eight workers share one uvicorn, and a
	// timeout would look like the loop being broken rather than the machine being busy.
	test.slow();

	// 1. The Steward sets the family up: Mary writes, Ruth reads her. Three identities in
	//    three cookie jars, all uniquely named — both Playwright projects share one uvicorn
	//    server and one SQLite file with `fullyParallel` on.
	const family = await aFamily(browser, page, 'Loop');
	const { journaler: mary, viewer: ruth, journalerName: maryName } = family;
	const reader = ruth.page;
	try {
		// 2. Claiming a Viewer link lands on the feed, not on `/` — the root page is for no one.
		await expect(reader).toHaveURL(/\/feed$/);
		await expect(reader).toHaveTitle(strings.titles.feed);

		// 3. Mary writes and publishes to the standing audience.
		const memoryTitle = `The kitchen table — ${uniqueName('memory')}`;
		const memoryBody = 'Everything important in that house was said sitting at it.';
		await publishEntry(mary.page, memoryTitle, memoryBody);

		// 4. The feed names Mary, carries the memory, and flags it as new.
		const feedRow = await reloadUntil(reader, '/feed', (target) =>
			target.getByTestId('feed-item').filter({ hasText: memoryTitle })
		);
		await expect(feedRow).toContainText(strings.viewer.feedHeadline(maryName, memoryTitle));
		await expect(feedRow.getByTestId('feed-item-new')).toHaveText(strings.viewer.feedNewChip);

		// The watermark doing its job: having been shown once, it is no longer new. Asserted
		// after a reload because that is the only thing that proves `markSeen` reached disk
		// rather than the flag merely being recomputed in a live component.
		await reader.reload();
		await expect(reader.getByTestId('feed-item').filter({ hasText: memoryTitle })).toBeVisible();
		await expect(reader.getByTestId('feed-item-new')).toHaveCount(0);
		await expect(reader.getByTestId('feed-new-count')).toHaveCount(0);

		// 5. Opening it renders the whole memory, with the date line the reading view always
		//    carries (unknown is still an answer, and it is still said out loud).
		await reader.getByTestId('feed-item').filter({ hasText: memoryTitle }).click();
		await expect(reader.getByTestId('viewer-entry-read')).toBeVisible();
		await expect(reader.getByTestId('viewer-entry-body')).toHaveText(memoryBody);
		await expect(reader.getByTestId('viewer-entry-occurred')).toBeVisible();

		// 6. Ruth asks a follow-up without leaving the story.
		const question = `What did you cook on it most, ${uniqueName('ask')}?`;
		await expect(reader.getByTestId('viewer-entry-ask')).toHaveText(
			strings.viewer.readAskAction(maryName)
		);
		await askFollowUp(reader, question);

		// 7. It reaches Mary's pile in another browser context, in Ruth's name — the join that
		//    six phases exist to make true.
		const pileRow = await reloadUntil(mary.page, '/questions', (target) =>
			target.getByTestId('question-row').filter({ hasText: question })
		);
		await expect(pileRow.getByTestId('question-attribution')).toHaveText(
			strings.prompts.fromPerson(ruth.name)
		);
		await expect(pileRow.getByTestId('question-about')).toHaveText(strings.prompts.aboutAnEntry);

		// 8. Mary answers it and publishes the answer to the standing audience.
		const answerTitle = `Sunday stew — ${uniqueName('answer')}`;
		const answerBody = 'Stew, mostly. And on birthdays, a cake nobody was allowed to look at.';
		await answerPileQuestion(mary.page, question, answerTitle, answerBody);

		// 9. The answer reaches Ruth's device — waited on through the feed, because that is the
		//    signal that her *mirror* holds it and the bell's link therefore has somewhere to go.
		await reloadUntil(reader, '/feed', (target) =>
			target.getByTestId('feed-item').filter({ hasText: answerTitle })
		);
		// The bell is online-only and uncached, and it re-fetches on load: by now the server has
		// had the notification since Mary published, so this is waiting on a request, not on a
		// sync cycle.
		await expect(reader.getByTestId('bell-count')).toHaveText('1');

		await reader.getByTestId('bell-open').click();
		await expect(reader.getByTestId('bell-panel')).toBeVisible();
		const item = reader.getByTestId('bell-item').filter({ hasText: answerTitle });
		await expect(item).toContainText(strings.viewer.bellAnswered(maryName));

		// ...and it goes somewhere: the answer itself, in full.
		await item.click();
		await expect(reader.getByTestId('viewer-entry-read')).toBeVisible();
		await expect(reader.getByTestId('viewer-entry-body')).toHaveText(answerBody);
		// The reading view names the question that sparked it, which is what makes this an
		// answer to Ruth rather than an unrelated story that happened to arrive.
		await expect(reader.getByTestId('viewer-entry-sparked')).toContainText(question);

		// 10. And her own list agrees, with a link that works.
		await reader.goto('/ask');
		const askRow = reader.getByTestId('ask-row').filter({ hasText: question });
		await expect(askRow).toBeVisible();
		await expect(askRow.getByTestId('ask-row-status')).toHaveText(
			strings.viewer.askAnswered(maryName)
		);
		await askRow.getByTestId('ask-row-open').click();
		await expect(reader.getByTestId('viewer-entry-body')).toHaveText(answerBody);
	} finally {
		await family.dispose();
	}
});

test('an asker can change a question until it is answered', async ({ browser, page }) => {
	// Two round trips through the pile (reword, then remove) plus the answer join at the end.
	test.slow();

	const family = await aFamily(browser, page, 'Reword');
	const { journaler: mary, viewer: ruth, journalerName: maryName } = family;
	const reader = ruth.page;
	try {
		// 1. Ruth asks a question, then reworks its own wording through "Change this question".
		await reader.goto('/ask');
		const original = `Was it always yours, ${uniqueName('ask')}?`;
		await reader.getByTestId('ask-composer-text').fill(original);
		await reader.getByTestId('ask-composer-submit').click();

		const row = reader.getByTestId('ask-row').filter({ hasText: original });
		await expect(row).toBeVisible();
		const reworded = `Whose table was it first, ${uniqueName('ask')}?`;
		await row.getByTestId('ask-row-change').click();
		await row.getByTestId('ask-row-edit-text').fill(reworded);
		await row.getByTestId('ask-row-edit-submit').click();
		// `row` is filtered by `original`, a live filter that stops matching the moment the text
		// changes — so the post-edit check needs its own locator, filtered by the new wording,
		// rather than expecting the (now non-matching) `row` to somehow contain it.
		const rewordedRow = reader.getByTestId('ask-row').filter({ hasText: reworded });
		await expect(rewordedRow).toBeVisible();
		await expect(rewordedRow.getByTestId('ask-row-change')).toBeVisible();

		// 2. She asks a second question, then takes it back — no Undo, it stays removed.
		const withdrawn = `Skip this one, ${uniqueName('ask')}?`;
		await reader.getByTestId('ask-composer-text').fill(withdrawn);
		await reader.getByTestId('ask-composer-submit').click();
		const withdrawnRow = reader.getByTestId('ask-row').filter({ hasText: withdrawn });
		await expect(withdrawnRow).toBeVisible();
		await withdrawnRow.getByTestId('ask-row-change').click();
		await withdrawnRow.getByTestId('ask-row-remove').click();
		await expect(reader.getByTestId('ask-removed')).toBeVisible();

		// 3. Mary's pile carries the reworded text, never the original, and never the withdrawn one.
		const pileRow = await reloadUntil(mary.page, '/questions', (target) =>
			target.getByTestId('question-row').filter({ hasText: reworded })
		);
		await expect(pileRow).toBeVisible();
		await expect(mary.page.getByTestId('question-row').filter({ hasText: original })).toHaveCount(
			0
		);
		await expect(mary.page.getByTestId('question-row').filter({ hasText: withdrawn })).toHaveCount(
			0
		);

		// 4. Mary answers the reworded question, and Ruth's row locks once it is answered.
		const answerTitle = `Grandmother's, of course — ${uniqueName('answer')}`;
		const answerBody = 'It came from her mother before that.';
		await answerPileQuestion(mary.page, reworded, answerTitle, answerBody);

		const answeredRow = await reloadUntil(reader, '/ask', (target) =>
			target.getByTestId('ask-row').filter({ hasText: reworded })
		);
		await expect(answeredRow.getByTestId('ask-row-status')).toHaveText(
			strings.viewer.askAnswered(maryName)
		);
		await expect(answeredRow.getByTestId('ask-row-change')).toHaveCount(0);
	} finally {
		await family.dispose();
	}
});
