import { expect, test } from '@playwright/test';
import { claimAsJournaler, claimJournalerOn } from './journaler';
import { createJournaler, createViewerLink, signInAsSteward, uniqueName } from './steward';
import {
	claimViewerOn,
	mirroredTitles,
	publishEntry,
	publishPrivateEntry,
	reloadUntil
} from './viewer';

/**
 * One device, two people — the family iPad the Steward sets up and then hands over.
 *
 * Every other spec gives each identity its own browser context, which is the right default and
 * is also why this went unnoticed: IndexedDB is scoped to the browser profile, and until
 * `adoptIdentity` nothing reconciled that with the fact that every row in it belongs to a
 * person. The second person inherited the first person's mirror and, worse, the first person's
 * pull cursor — and `pull` only ever sends `rev > cursor`, so every memory at or below that
 * watermark was withheld from them permanently, while search (which asks the server) still found
 * it and the mirror-only reading view said it was not on this device.
 *
 * **Two elders, not one**, and that is the whole design of the test. With a single journal the
 * cursor half is unprovable: whatever the reader is entitled to, the elder's leftover mirror
 * already holds a copy of it, so "the story is on the feed" passes just as happily against the
 * broken build. Giving the reader a grant on a *second* journal — one this device has never
 * pulled a single row of — makes the story's arrival impossible to fake. It can only have come
 * from a pull that started at nothing.
 */

test('a device that changes hands gives the new person their own mirror', async ({
	browser,
	page
}) => {
	// Two journals, three claims and several sync round trips; the default per-test budget is
	// not enough while the workers share one uvicorn.
	test.slow();

	await signInAsSteward(page);

	// The elder the reader is actually here for. Everything they write happens on their own
	// device, before the shared one is ever handed over.
	const farName = uniqueName('HandFar');
	const farLink = await createJournaler(page, farName);
	const far = await claimAsJournaler(browser, farLink, farName);

	// The elder who has the shared device first, and whose mirror must not outlive them on it.
	// Creating a Journaler leaves the Steward on that person's page, so each of the two calls
	// below has to be sent back to `/admin` first.
	await page.goto('/admin');
	const nearName = uniqueName('HandNear');
	const nearLink = await createJournaler(page, nearName);

	// `createViewerLink` reads the journal picker, which likewise only exists on `/admin`.
	await page.goto('/admin');
	const readerName = uniqueName('HandRd');
	const readerLink = await createViewerLink(page, readerName, farName);

	const device = await browser.newContext();
	try {
		// 1. The far elder publishes first, so their story sits *below* whatever watermark the
		//    shared device later reaches. That ordering is what the cursor assertion rests on.
		const farTitle = `The coast road — ${uniqueName('far')}`;
		await publishEntry(far.page, farTitle, 'We took the long way because nobody was in a hurry.');

		// 2. The near elder claims the shared device and writes on it: one story for the family,
		//    one kept back.
		const shared = await device.newPage();
		await claimJournalerOn(shared, nearLink, nearName);

		const nearShared = `The orchard — ${uniqueName('near')}`;
		const nearPrivate = `Not yet — ${uniqueName('private')}`;
		await publishEntry(shared, nearShared, 'Three trees, and only one of them any good.');
		await publishPrivateEntry(shared, nearPrivate, 'A thing I would rather keep to myself.');

		// Both on their own screen, loaded fresh. The reload is not decoration: it is what runs a
		// full sync cycle to completion, so the cursor this device carries into the hand-over is
		// genuinely past the far elder's story. Without it these assertions could pass on a device
		// that had simply never got far enough to go wrong.
		await reloadUntil(shared, '/journal', (target) =>
			target.getByTestId('journal-entry').filter({ hasText: nearPrivate })
		);
		await expect(shared.getByTestId('journal-entry').filter({ hasText: nearShared })).toBeVisible();

		// 3. The same device is handed to the reader, who claims their own link on it — the same
		//    tab, the same cookie jar, the same IndexedDB. That is the whole scenario.
		const reader = shared;
		await claimViewerOn(reader, readerLink);

		// 4. A story this device has never held a row of reaches them — from a cursor that starts
		//    at nothing, because there is no other way for it to arrive.
		await reloadUntil(reader, '/feed', (target) =>
			target.getByTestId('feed-item').filter({ hasText: farTitle })
		);

		// 5. And the near elder's mirror left with the near elder — the story they shared with
		//    their own family as much as the one they kept back, because this reader has no grant
		//    on that journal at all. The DOM cannot prove this (a client holding the rows and
		//    declining to draw them would look identical), so it is read out of IndexedDB.
		const titles = await mirroredTitles(reader);
		expect(titles, 'the far elder’s memory must be mirrored, or this proves nothing').toContain(
			farTitle
		);
		expect(titles).not.toContain(nearShared);
		expect(titles).not.toContain(nearPrivate);
	} finally {
		await device.close();
		await far.dispose();
	}
});
