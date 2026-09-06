import type { Locator, Page } from '@playwright/test';
import { expect, test } from './fixtures';
import { aFamily, publishEntry, publishPrivateEntry } from './viewer';
import { uniqueName } from './steward';

/**
 * Search, from the reader's side.
 *
 * The canonical case from ARCHITECTURE.md §Search — somebody types a person's name and gets
 * every permitted memory that mentions them. Runs against the same `aFamily` fixture the
 * viewer specs use, so what it proves is what a real family sees, not what a factory built.
 *
 * Cross-journal grouping is **not** exercised here, and cannot be: a Viewer cannot be given
 * a second journal through any current surface (`create_viewer` makes the grant with the
 * person, reissuing a link copies the payload it already had, and there is no add-grant
 * endpoint). Grouping is covered at unit level in `backend/tests/test_search_service.py`
 * (`test_search_groups_by_journal`) and `frontend/src/lib/search/local.test.ts`. Closing this
 * gap is a Steward-admin change, not a search change.
 */

/**
 * Navigate to `/search`, submit `query`, and keep retrying until `find` appears.
 *
 * The server search depends on the Journaler's push having already landed — the same
 * cross-context timing `reloadUntil` in `viewer.ts` waits out — so a plain submit-and-assert
 * would be racing the push rather than the search itself.
 */
async function searchUntil(
	page: Page,
	query: string,
	find: (page: Page) => Locator,
	timeout = 45_000
): Promise<Locator> {
	await expect
		.poll(
			async () => {
				await page.goto('/search');
				await page.getByTestId('search-input').fill(query);
				await page.getByTestId('search-submit').click();
				return find(page)
					.first()
					.waitFor({ state: 'visible', timeout: 2_000 })
					.then(() => true)
					.catch(() => false);
			},
			{ timeout }
		)
		.toBe(true);
	return find(page);
}

test("a viewer finds a permitted story by a person's name", async ({ browser, page }) => {
	// `searchUntil`'s own poll runs up to 45s; Playwright's default per-test timeout is 30s,
	// which would kill the test mid-poll on a slow run before the retry logic gets to finish
	// (the same reasoning `export-import.spec.ts` already applies to `reloadUntil`).
	test.slow();

	const family = await aFamily(browser, page, 'Se');
	try {
		const term = uniqueName('Ruth');
		const title = `The wedding by the lake — ${uniqueName('story')}`;
		const otherTitle = `An ordinary Tuesday — ${uniqueName('other')}`;
		await publishEntry(family.journaler.page, title, `${term} danced until midnight.`);
		await publishEntry(family.journaler.page, otherTitle, 'Nothing much happened at all.');

		const reader = family.viewer.page;
		await searchUntil(reader, term, (target) => target.getByTestId('search-hit'));

		const hits = reader.getByTestId('search-hit');
		await expect(hits).toHaveCount(1);
		await expect(hits).toContainText(title);
		await expect(hits.locator('mark')).toContainText(term);
	} finally {
		await family.dispose();
	}
});

test('search never returns a private story', async ({ browser, page }) => {
	// See the note on the previous test: `searchUntil`'s 45s poll outlives the 30s default.
	test.slow();

	const family = await aFamily(browser, page, 'SePr');
	try {
		const term = uniqueName('sunflower');
		const publicTitle = `The garden in June — ${uniqueName('pub')}`;
		const privateTitle = `A secret nobody else should read — ${uniqueName('priv')}`;
		await publishEntry(family.journaler.page, publicTitle, `A field of ${term}, endless.`);
		await publishPrivateEntry(family.journaler.page, privateTitle, `Also about ${term}.`);

		const reader = family.viewer.page;
		await searchUntil(reader, term, (target) => target.getByTestId('search-hit'));

		const hits = reader.getByTestId('search-hit');
		await expect(hits).toHaveCount(1);
		await expect(hits).toContainText(publicTitle);
		await expect(hits).not.toContainText(privateTitle);
	} finally {
		await family.dispose();
	}
});

test('tapping a result opens the story with the match highlighted', async ({ browser, page }) => {
	// See the note on the first test in this file: `searchUntil`'s 45s poll outlives the 30s
	// default.
	test.slow();

	const family = await aFamily(browser, page, 'SeTap');
	try {
		const term = uniqueName('lighthouse');
		const title = `The keeper's diary — ${uniqueName('story')}`;
		await publishEntry(family.journaler.page, title, `A ${term} stood at the edge of the cliff.`);

		const reader = family.viewer.page;
		const hit = await searchUntil(reader, term, (target) => target.getByTestId('search-hit'));

		await hit.first().click();

		await expect(reader).toHaveURL(/\?q=/);
		const body = reader.getByTestId('viewer-entry-body');
		// `term` (from `uniqueName`) tokenizes into more than one word, so more than one <mark>
		// is expected — the first is the one that matters here.
		await expect(body.locator('mark').first()).toBeVisible();
		await expect(body.locator('mark').first()).toContainText(term.split('-')[0]);
	} finally {
		await family.dispose();
	}
});
