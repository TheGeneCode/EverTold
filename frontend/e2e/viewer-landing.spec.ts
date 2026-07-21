import { expect, test } from '@playwright/test';
import { createJournaler, createViewerLink, signInAsSteward, uniqueName } from './steward';
import { strings } from '../src/lib/strings';

/**
 * `docs/plan-notes.md` (phase 5) pins that `+layout.svelte`'s second effect — the one added to
 * fix a newly claimed Journaler getting stranded on `/` — re-checks auth on *every* arrival at
 * `/`, and that a Viewer legitimately stays there (their own screens land in phase 8). Every
 * other phase-5 spec only ever exercises the Journaler side of that effect
 * (`signInAsNewJournaler` always ends at `/home`), so the Viewer branch — the one case where
 * `routeFromRoot` does *not* navigate away — has never actually run in this suite.
 *
 * That branch is reachable today: the claim flow already has a `viewer` phase
 * (`join/+page.svelte`), and both its buttons end by calling `goto('/')`, exactly like the
 * Journaler's "Start writing". This spec is the regression guard for that path: it must land
 * cleanly on the root placeholder rather than spinning, looping, or — since the re-check's
 * `.catch` sets the same `failed` flag the boot effect uses — flashing the generic offline
 * error over a page that loaded just fine.
 */
test('a newly claimed Viewer lands on the root page without a boot error', async ({
	browser,
	page
}) => {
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

		await expect(viewerPage).toHaveURL(/\/$/);
		// The root page's own health fetch must have actually rendered — not merely "no
		// crash" but real content — which rules out the boot gate silently stalling `ready`.
		await expect(viewerPage.getByTestId('health-headline')).toBeVisible();
		await expect(viewerPage.getByTestId('boot-error')).not.toBeAttached();
		await expect(viewerPage).toHaveTitle(strings.titles.app);
	} finally {
		await context.close();
	}
});
