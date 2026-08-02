import { expect, test } from '@playwright/test';
import { createJournaler, createViewerLink, signInAsSteward, uniqueName } from './steward';
import { strings } from '../src/lib/strings';

/**
 * `docs/plan-notes.md` (phase 5) pins that `+layout.svelte`'s second effect — the one added to
 * fix a newly claimed Journaler getting stranded on `/` — re-checks auth on *every* arrival at
 * `/`. Every other spec only ever exercises the Journaler side of that effect
 * (`signInAsNewJournaler` always ends at `/home`), so the Viewer branch has never actually run
 * anywhere else in this suite.
 *
 * That branch matters more than it did: the Viewer's own screens have since landed, so
 * `routeFromRoot` no longer leaves a reader on the root placeholder — it sends them to their
 * feed. This spec is the regression guard for that path, and the regression it guards is
 * unchanged: the re-check must land cleanly rather than spinning, looping, or — since its
 * `.catch` sets the same `failed` flag the boot effect uses — flashing the generic offline
 * error over a page that loaded just fine.
 *
 * The claim itself is done inline rather than through `e2e/viewer.ts::claimAsViewer`, because
 * that helper asserts the landing this spec exists to prove: using it here would make the test
 * a check that the helper agrees with itself.
 */
test('a newly claimed Viewer lands on their feed', async ({ browser, page }) => {
	const journalerName = uniqueName('ViewJournaler');
	await signInAsSteward(page);
	await createJournaler(page, journalerName);
	await page.goto('/admin');
	const claimUrl = await createViewerLink(page, uniqueName('View'), journalerName);

	// A fresh context, same reason every journaler spec uses one: claiming sets a session
	// cookie, and reusing the Steward's page would leave two identities in one cookie jar.
	const context = await browser.newContext();
	const viewerPage = await context.newPage();
	try {
		await viewerPage.goto(claimUrl);
		await expect(viewerPage.getByTestId('join-greeting')).toBeVisible();

		// Skipping the email prompt is the shortest path to the same `goto('/')` the "Save my
		// email" button also ends with.
		await viewerPage.getByTestId('join-email-skip').click();

		await expect(viewerPage).toHaveURL(/\/feed$/);
		// The feed must have actually rendered — not merely "no crash" but real content, which
		// is what rules out the boot gate silently stalling `ready`. Empty is the right content
		// for a Journaler who has not published: this reader has a feed, and it teaches.
		await expect(viewerPage.getByTestId('feed-empty')).toBeVisible();
		await expect(viewerPage.getByTestId('tab-feed')).toBeVisible();
		await expect(viewerPage.getByTestId('boot-error')).not.toBeAttached();
		await expect(viewerPage).toHaveTitle(strings.titles.feed);
	} finally {
		await context.close();
	}
});
