import { expect, test } from './fixtures';
import { claimAsJournaler, writeBody } from './journaler';
import { createJournaler, signInAsSteward, uniqueName } from './steward';
import { askFollowUp, publishEntry, reloadUntil, signInAsNewViewer } from './viewer';
import { strings } from '../src/lib/strings';

/**
 * Phase 5, end to end: a public follow-up reaches the rest of the family, a private one stays
 * between the asker and the Journaler, and both surfaces (the story, and Questions) tell the
 * truth about which is which.
 *
 * The unit layer (`sync/mirror/publicQuestions.test.ts`, `publicQuestions.test.ts`, `readPage.svelte.test.ts`,
 * `viewer/askPage/`) covers the reader and the two pages in isolation; this is the join —
 * a question typed by one Viewer, with a chosen audience, comes out (or does not) in another
 * Viewer's browser, and the Journaler's own screen tells the two apart.
 */
test('a public question reaches the family; a private one does not', async ({ browser, page }) => {
	// Two Viewers, one Journaler, and several sync round trips between them — the same budget
	// `viewer-family-loop.spec.ts` gives itself for the same reason.
	test.slow();

	await signInAsSteward(page);
	const journalerName = uniqueName('PPQWr');
	const claimUrl = await createJournaler(page, journalerName);
	const mary = await claimAsJournaler(browser, claimUrl, journalerName);
	const viewerA = await signInAsNewViewer(browser, page, journalerName, 'PPQA');
	const viewerB = await signInAsNewViewer(browser, page, journalerName, 'PPQB');

	try {
		const memoryTitle = `Sunday dinner — ${uniqueName('memory')}`;
		await publishEntry(
			mary.page,
			memoryTitle,
			'Everyone came, even the ones who said they would not.'
		);

		// 1. Viewer A opens the shared story and asks a follow-up, leaving the audience on its
		//    default (public).
		const rowA = await reloadUntil(viewerA.page, '/feed', (target) =>
			target.getByTestId('feed-item').filter({ hasText: memoryTitle })
		);
		await rowA.click();
		await expect(viewerA.page.getByTestId('viewer-entry-read')).toBeVisible();
		const storyPath = new URL(viewerA.page.url()).pathname;

		const publicQuestion = `Who made the pie, ${uniqueName('ask')}?`;
		await askFollowUp(viewerA.page, publicQuestion);

		// 2. Viewer B opens the same story: the family question is present and names Viewer A.
		const familyQuestion = await reloadUntil(viewerB.page, storyPath, (target) =>
			target.getByTestId('family-question')
		);
		await expect(familyQuestion).toContainText(viewerA.name);
		await expect(familyQuestion).toContainText(publicQuestion);

		// 3. Viewer A asks a second question, switching to private first. The composer stayed
		//    open after the first send, so this reaches straight for the visibility choice.
		const privateQuestion = `What did you whisper to Grandpa, ${uniqueName('ask')}?`;
		await viewerA.page.getByTestId('ask-visibility-private').click();
		await viewerA.page.getByTestId('viewer-followup-text').fill(privateQuestion);
		await viewerA.page.getByTestId('viewer-followup-submit').click();
		await expect(viewerA.page.getByTestId('viewer-followup-sent')).toHaveText(
			strings.viewer.askSent
		);

		// 4. Viewer B reloads: still exactly one family-question — the private one never reaches
		//    a mirror that is not the asker's or the Journaler's.
		await viewerB.page.reload();
		await expect(viewerB.page.getByTestId('family-question')).toHaveCount(1);
		await expect(viewerB.page.getByTestId('family-question')).toContainText(publicQuestion);

		// 5. The Journaler opens Questions: the private one carries a privacy note. Answering it
		//    shows the audience notice, and saving with no touch to the visibility control is what
		//    leaves the answer shared with the asker alone.
		const pileRow = await reloadUntil(mary.page, '/questions', (target) =>
			target.getByTestId('question-row').filter({ hasText: privateQuestion })
		);
		await expect(pileRow.getByTestId('question-privacy-note')).toContainText(viewerA.name);
		await pileRow.getByTestId('question-answer').click();
		await expect(mary.page).toHaveURL(/\/write\?prompt=/);

		const answerTitle = `Just for you — ${uniqueName('answer')}`;
		const answerBody = 'A little something only for the one who asked.';
		await writeBody(mary.page, answerBody);
		await mary.page.getByTestId('entry-title').fill(answerTitle);
		// Two waits, not one: once the body has settled the chip already reads "Safe ✓", so
		// waiting on "Saving…" first pins this assertion to the title's own edit, not the body's
		// (see `viewer.ts::writeStory`).
		await expect(mary.page.getByTestId('save-status')).toHaveText(strings.editor.savingPending);
		await expect(mary.page.getByTestId('save-status')).toHaveText(strings.editor.savedShared);

		await expect(mary.page.getByTestId('answer-audience-notice')).toContainText(viewerA.name);
		await mary.page.getByTestId('entry-save').click();
		await expect(mary.page.getByTestId('save-confirmation')).toBeVisible();

		// 6. Viewer B's feed never hears of it; Viewer A's does, because the answer starts shared
		//    with its asker.
		await viewerB.page.goto('/feed');
		await expect(
			viewerB.page.getByTestId('feed-item').filter({ hasText: answerTitle })
		).toHaveCount(0);

		const answerRow = await reloadUntil(viewerA.page, '/feed', (target) =>
			target.getByTestId('feed-item').filter({ hasText: answerTitle })
		);
		await expect(answerRow).toBeVisible();
	} finally {
		await mary.dispose();
		await viewerA.dispose();
		await viewerB.dispose();
	}
});
