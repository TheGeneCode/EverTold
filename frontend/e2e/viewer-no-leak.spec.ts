import { expect, test, type Page } from '@playwright/test';
import { uniqueName } from './steward';
import { aFamily, answerPileQuestion, askFollowUp, publishEntry, reloadUntil } from './viewer';
import { strings } from '../src/lib/strings';

/**
 * The two things that must not happen, asserted as absences.
 *
 * Asserting the wrong absence is worse than having no test at all, so each of these checks the
 * *shape* the code actually produces: a private answer renders an `ask-row` with the answered
 * label and **no `ask-row-open` at all**, so what is asserted is the absence of a link — never
 * the presence of different copy, which a client-side filter could fake just as easily.
 *
 * The strongest assertion in the file is the IndexedDB one. Everything above it could in
 * principle be satisfied by a client that received the answer and chose not to draw it; only
 * "the row is not in this device's mirror" proves the server never sent it.
 */

/**
 * The id of the Journaler's entry with this title, once the *server* agrees it is private.
 *
 * A setup precondition rather than an assertion, which is why it is allowed to ask the API the
 * way `prompt-loop.spec.ts` does. Two things make it necessary, and both are honest product
 * behaviour rather than defects:
 *
 *  * **"Keep this private" is an outbox op like any other write.** The confirmation copy flips
 *    the moment the local mirror is updated, and for a beat after that the answer really is
 *    published to the standing audience — the only path the UI offers is publish-then-narrow. A
 *    no-leak assertion made inside that window would be asserting against a story that was
 *    genuinely shared at the time.
 *  * **Nothing may navigate while that push is in flight.** A tab that leaves mid-push strands
 *    the op's claim for `CLAIM_TIMEOUT_MS`, so the change would not land for up to a minute
 *    (the same trap `offline.spec.ts`'s chip test documents). `page.request` rides the page's
 *    cookie jar without navigating it, so the id is read without ever leaving the editor.
 */
async function privateAnswerId(page: Page, title: string): Promise<string> {
	let found: string | null = null;
	await expect
		.poll(
			async () => {
				const response = await page.request.post('/api/sync/pull', {
					data: { cursor: 0, limit: 200 }
				});
				expect(response.ok(), await response.text()).toBe(true);
				const { entries } = (await response.json()) as {
					entries: { id: string; title: string | null; visibility: string }[];
				};
				const entry = entries.find((row) => row.title === title);
				found = entry?.id ?? null;
				return entry?.visibility ?? null;
			},
			{ timeout: 30_000 }
		)
		.toBe('private');

	// Non-null: the poll only settles on a row it actually found.
	return found as unknown as string;
}

/** Every title in this device's `entries` store, read straight out of IndexedDB. */
function mirroredTitles(page: Page): Promise<string[]> {
	return page.evaluate(
		() =>
			new Promise<string[]>((resolve, reject) => {
				// Opened with no version so this never triggers an upgrade of the app's own schema;
				// a store that does not exist yet simply yields nothing to find.
				const request = indexedDB.open('evertold');
				request.onerror = () => reject(new Error('could not open the mirror'));
				request.onsuccess = () => {
					const database = request.result;
					if (!database.objectStoreNames.contains('entries')) {
						database.close();
						resolve([]);
						return;
					}
					const rows = database.transaction('entries', 'readonly').objectStore('entries').getAll();
					rows.onerror = () => {
						database.close();
						reject(new Error('could not read the mirror'));
					};
					rows.onsuccess = () => {
						const titles = (rows.result as { title: string | null }[])
							.map((row) => row.title)
							.filter((title): title is string => title !== null);
						database.close();
						resolve(titles);
					};
				};
			})
	);
}

test('an answer the asker cannot see is never mentioned', async ({ browser, page }) => {
	// Three contexts and several sync round trips; see the family-loop spec for why the default
	// per-test budget is not enough while eight workers share one uvicorn.
	test.slow();

	const family = await aFamily(browser, page, 'Leak');
	const { journaler: mary, journalerName: maryName } = family;
	const reader = family.viewer.page;
	try {
		// 1. An ordinary shared memory, read, and a follow-up asked about it.
		const memoryTitle = `The long drive home — ${uniqueName('memory')}`;
		await publishEntry(
			mary.page,
			memoryTitle,
			'We took the coast road because nobody was in a hurry.'
		);

		const feedRow = await reloadUntil(reader, '/feed', (target) =>
			target.getByTestId('feed-item').filter({ hasText: memoryTitle })
		);
		await feedRow.click();
		await expect(reader.getByTestId('viewer-entry-read')).toBeVisible();

		const question = `Who was driving, ${uniqueName('ask')}?`;
		await askFollowUp(reader, question);

		// 2. Mary answers — and keeps the answer to herself.
		const answerTitle = `Just for me — ${uniqueName('secret')}`;
		const answerBody = 'A thing I would rather remember on my own for now.';
		// The ask is pushed from the outbox, so wait for it to surface on Mary's pile before
		// asking her to answer it — `answerPileQuestion` looks the row up by its words.
		await reloadUntil(mary.page, '/questions', (target) =>
			target.getByTestId('question-row').filter({ hasText: question })
		);
		await answerPileQuestion(mary.page, question, answerTitle, answerBody, 'private');
		const answerId = await privateAnswerId(mary.page, answerTitle);

		// 3. Ruth's device catches up. The sync point is her own question flipping to answered:
		//    the prompt row *does* reach her (she wrote it), so this proves her mirror has
		//    advanced past the answer rather than merely not having pulled yet — which is what
		//    would make every assertion below vacuously true.
		const askRow = await reloadUntil(reader, '/ask', (target) =>
			target
				.getByTestId('ask-row')
				.filter({ hasText: question })
				.filter({ hasText: strings.viewer.askAnswered(maryName) })
		);

		// The row says it was answered and offers nothing to open. The absence of the link is
		// the assertion — `ask-row-open` is rendered only for a status carrying an entry id, and
		// only the server can produce one.
		await expect(askRow.getByTestId('ask-row-status')).toHaveText(
			strings.viewer.askAnswered(maryName)
		);
		await expect(askRow.getByTestId('ask-row-open')).toHaveCount(0);

		// Nothing on this screen names the answer, in any copy, anywhere.
		await expect(reader.locator('body')).not.toContainText(answerTitle);

		// The bell has nothing to say: no count on the button, and the panel says so plainly
		// rather than listing something unopenable.
		await expect(reader.getByTestId('bell-count')).toHaveCount(0);
		await reader.getByTestId('bell-open').click();
		await expect(reader.getByTestId('bell-panel')).toBeVisible();
		await expect(reader.getByTestId('bell-empty')).toHaveText(strings.viewer.bellEmpty);
		await expect(reader.getByTestId('bell-item')).toHaveCount(0);
		await reader.getByTestId('bell-close').click();

		// The feed still holds the shared memory and has never heard of the answer.
		await reader.goto('/feed');
		await expect(reader.getByTestId('feed-item').filter({ hasText: memoryTitle })).toBeVisible();
		await expect(reader.getByTestId('feed-item').filter({ hasText: answerTitle })).toHaveCount(0);
		await expect(reader.locator('body')).not.toContainText(answerTitle);

		// The one that cannot be faked by a client-side filter: the row is not on the device.
		const titles = await mirroredTitles(reader);
		expect(titles, 'the shared memory must be mirrored, or this proves nothing').toContain(
			memoryTitle
		);
		expect(titles).not.toContain(answerTitle);

		// 4. And the direct URL — the thing a leaked id would buy someone — is a kind dead end.
		await reader.goto(`/read/${answerId}`);
		await expect(reader.getByTestId('viewer-entry-error')).toBeVisible();
		await expect(reader.getByTestId('viewer-entry-error')).toContainText(
			strings.viewer.readMissing
		);
		await expect(reader.getByTestId('viewer-entry-body')).toHaveCount(0);
	} finally {
		await family.dispose();
	}
});

/**
 * Revocation, as a family can actually perform it today.
 *
 * There is no "revoke this person's access" button: a Viewer's reach is their audience
 * membership, so taking them out of the journal's standing group on `/admin/audiences` *is*
 * the revocation, and it is the one a Steward would reach for.
 *
 * What that changes, and where — worth stating because the two halves look contradictory:
 *
 * * **Server-checked surfaces change at once**, in the reader's existing tab with no re-claim.
 *   The bell and the answered-question link are re-resolved on every request, so they go quiet
 *   immediately. This is the half that matters for the leak.
 * * **The device's mirror goes stale, not empty.** Removing somebody from an audience does not
 *   bump any entry's `rev`, so an incremental pull revisits nothing and sends no tombstone, and
 *   the already-downloaded stories stay on the already-open tab. That is the disposable-cache
 *   design working as documented, not a leak: the server is the source of truth, and it has
 *   stopped serving those rows. Proven below on a device with the same session and a fresh
 *   mirror — the state every re-mirror, reinstall and second device arrives in.
 */
test('a revoked grant takes effect mid-session', async ({ browser, page }) => {
	test.slow();

	const family = await aFamily(browser, page, 'Revk');
	const { steward, journaler: mary, viewer: ruth, journalerName: maryName } = family;
	const reader = ruth.page;
	try {
		// 1. Ruth reads a memory, asks about it, and has the answer in hand.
		const memoryTitle = `The orchard — ${uniqueName('memory')}`;
		await publishEntry(mary.page, memoryTitle, 'Three trees, and only one of them any good.');

		const feedRow = await reloadUntil(reader, '/feed', (target) =>
			target.getByTestId('feed-item').filter({ hasText: memoryTitle })
		);
		await feedRow.click();
		await expect(reader.getByTestId('viewer-entry-read')).toBeVisible();
		const readingUrl = reader.url();

		const question = `Which tree was the good one, ${uniqueName('ask')}?`;
		await askFollowUp(reader, question);

		const answerTitle = `The one by the wall — ${uniqueName('answer')}`;
		await reloadUntil(mary.page, '/questions', (target) =>
			target.getByTestId('question-row').filter({ hasText: question })
		);
		await answerPileQuestion(mary.page, question, answerTitle, 'The one closest to the wall.');

		// Her session is fully in the good state before anything is taken away: a link to open,
		// and a bell that rang. Without this the assertions below could pass against a family
		// that never worked in the first place.
		await reloadUntil(reader, '/ask', (target) => target.getByTestId('ask-row-open'));
		await expect(reader.getByTestId('bell-count')).toHaveText('1');

		// 2. The Steward changes their mind, through the screens a real family has.
		await steward.goto('/admin/audiences');
		const section = steward.locator('section').filter({
			has: steward.getByRole('heading', { level: 2, name: `${maryName}'s journal`, exact: true })
		});
		// The journal's auto-created standing group ("Family"), which is where `create_viewer`
		// put Ruth and is therefore the whole of her reach.
		const standingGroup = section.getByTestId('audience-group').first();
		const membership = standingGroup.getByLabel(ruth.name);
		await expect(membership).toBeChecked();
		await membership.uncheck();
		// Membership autosaves on toggle; the summary line is what says the server agreed.
		await expect(standingGroup.getByText(strings.audiences.noMembers)).toBeVisible();

		// 3. Ruth's open session, no re-claim, no new tab. Everything the server re-checks on
		//    every read goes quiet.
		await reader.goto('/ask');
		const askRow = reader.getByTestId('ask-row').filter({ hasText: question });
		await expect(askRow).toBeVisible();
		await expect(askRow.getByTestId('ask-row-open')).toHaveCount(0);
		await expect(reader.getByTestId('bell-count')).toHaveCount(0);
		await reader.getByTestId('bell-open').click();
		await expect(reader.getByTestId('bell-empty')).toHaveText(strings.viewer.bellEmpty);

		// 4. And on a device with the same session but a fresh mirror — a reinstall, a second
		//    phone, or simply the next full re-mirror — there is nothing left to read at all.
		const rebuilt = await browser.newContext({
			storageState: await reader.context().storageState()
		});
		try {
			const fresh = await rebuilt.newPage();
			await fresh.goto('/feed');
			await expect(fresh.getByTestId('feed-empty')).toBeVisible();
			await expect(fresh.getByTestId('feed-item')).toHaveCount(0);

			await fresh.goto(new URL(readingUrl).pathname);
			await expect(fresh.getByTestId('viewer-entry-error')).toBeVisible();
			await expect(fresh.getByTestId('viewer-entry-body')).toHaveCount(0);

			await expect(fresh.getByTestId('bell-count')).toHaveCount(0);
		} finally {
			await rebuilt.close();
		}
	} finally {
		await family.dispose();
	}
});
