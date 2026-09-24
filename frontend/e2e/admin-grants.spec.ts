import type { Browser, Page } from '@playwright/test';
import { expect, test } from './fixtures';
import {
	createJournaler,
	createViewerLink,
	journalIdFromPersonPage,
	signInAsSteward,
	uniqueName
} from './steward';
import { claimAsJournaler, type JournalerSession } from './journaler';
import { claimAsViewer, publishEntry, reloadUntil, type ViewerSession } from './viewer';

/**
 * `admin/people/[id]`'s "Journals they can read" section, end to end. The pure branch logic
 * (`grantableJournals`) and the component's own render/error cases have a full Vitest backstop
 * (`lib/admin/grants.test.ts`, `lib/admin/personPage/grants.svelte.test.ts`); these specs are the only
 * place that proves granting and revoking actually reach a second browser context — the
 * Viewer's journal switcher and `/feed` picking the change up with no re-claim.
 */

interface TwoJournalSetup {
	steward: Page;
	journalerB: JournalerSession;
	viewer: ViewerSession;
	journalerNameB: string;
	journalIdB: string;
	titleA: string;
	titleB: string;
	dispose: () => Promise<void>;
}

/**
 * Two Journalers, each with a published entry, and a Viewer invited to only the first — the
 * starting point both specs below grant a second journal onto.
 *
 * Ends with the Steward on the new Viewer's own person page: `createViewerLink` leaves them
 * there, and that page is exactly where the grant section lives, so neither caller needs to
 * navigate before granting.
 */
async function setUpTwoJournals(
	browser: Browser,
	page: Page,
	prefix: string
): Promise<TwoJournalSetup> {
	await signInAsSteward(page);

	const journalerNameA = uniqueName(`${prefix}A`);
	const claimUrlA = await createJournaler(page, journalerNameA);
	const journalerA = await claimAsJournaler(browser, claimUrlA, journalerNameA);
	const titleA = `A's memory — ${uniqueName('memA')}`;
	await publishEntry(journalerA.page, titleA, 'The first journal has something to say.');

	await page.goto('/admin');
	const journalerNameB = uniqueName(`${prefix}B`);
	const claimUrlB = await createJournaler(page, journalerNameB);
	// Read while the Steward is still on B's own person page — the one place a journal id is
	// exposed without an endpoint dedicated to it (see `journalIdFromPersonPage`'s own docstring).
	const journalIdB = await journalIdFromPersonPage(page);
	const journalerB = await claimAsJournaler(browser, claimUrlB, journalerNameB);
	const titleB = `B's memory — ${uniqueName('memB')}`;
	await publishEntry(journalerB.page, titleB, 'The second journal has its own story.');

	await page.goto('/admin');
	const viewerName = uniqueName(`${prefix}Rd`);
	const claimUrlV = await createViewerLink(page, viewerName, journalerNameA);
	const viewer = await claimAsViewer(browser, claimUrlV, viewerName);

	return {
		steward: page,
		journalerB,
		viewer,
		journalerNameB,
		journalIdB,
		titleA,
		titleB,
		dispose: async () => {
			await journalerA.dispose();
			await journalerB.dispose();
			await viewer.dispose();
		}
	};
}

/** Grant journal B from the Viewer's person page. Asserts the row count the response settles on. */
async function grantJournalB(steward: Page, journalerNameB: string): Promise<void> {
	await steward.getByTestId('grant-add').click();
	await steward.getByTestId('grant-journal').selectOption({ label: journalerNameB });
	await steward.getByTestId('grant-submit').click();
	// The Viewer already holds A's grant from `createViewerLink`, so a successful grant of B
	// brings the row count to two.
	await expect(steward.getByTestId('grant-row')).toHaveCount(2);
}

test('a Steward grants an existing Viewer a second journal', async ({ browser, page }) => {
	// Two Journalers, two published entries, three browser contexts and a cross-context sync
	// round trip — the same budget `viewer-no-leak.spec.ts` gives itself for less.
	test.slow();

	const setup = await setUpTwoJournals(browser, page, 'Gr');
	const { steward, viewer, journalerNameB, titleA, titleB } = setup;
	try {
		await grantJournalB(steward, journalerNameB);

		const switcher = await reloadUntil(viewer.page, '/feed', (target) =>
			target.getByTestId('journal-switcher')
		);
		await expect(switcher.locator('option')).toHaveCount(2);

		// `/feed` takes one mirror snapshot per mount (see `reloadUntil`'s own docstring): the
		// switcher settling only proves the journal *list* refreshed, not that the sync engine's
		// own pull — a separate, unawaited cycle kicked off by the same reload — has landed B's
		// entry in the mirror yet. Each title gets its own poll for the same reason the no-leak
		// spec's cross-context hand-offs do.
		await reloadUntil(viewer.page, '/feed', (target) =>
			target.getByTestId('feed-item').filter({ hasText: titleA })
		);
		await reloadUntil(viewer.page, '/feed', (target) =>
			target.getByTestId('feed-item').filter({ hasText: titleB })
		);
	} finally {
		await setup.dispose();
	}
});

test("revoking removes the second journal from the reader's app", async ({ browser, page }) => {
	test.slow();

	const setup = await setUpTwoJournals(browser, page, 'Rv');
	const { steward, viewer, journalerNameB, journalIdB } = setup;
	try {
		await grantJournalB(steward, journalerNameB);
		await reloadUntil(viewer.page, '/feed', (target) => target.getByTestId('journal-switcher'));

		const revokedRow = steward
			.getByTestId('grant-row')
			.filter({ hasText: `${journalerNameB}'s journal` });
		await revokedRow.getByTestId('grant-revoke').click();
		await expect(steward.getByTestId('grant-row')).toHaveCount(1);

		// No re-claim, no new tab: a fresh load is the same sync cycle the switcher's own
		// `onMount` would run, and it is what proves the reader's app — not just the server —
		// has caught up.
		await expect
			.poll(async () => {
				await viewer.page.goto('/feed');
				return viewer.page.getByTestId('journal-switcher').count();
			})
			.toBe(0);

		await viewer.page.goto(`/journals/${journalIdB}`);
		await expect(viewer.page.getByTestId('viewer-journal-entry')).toHaveCount(0);
	} finally {
		await setup.dispose();
	}
});
