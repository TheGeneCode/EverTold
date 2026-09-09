import type { Page } from '@playwright/test';
import { expect, test } from './fixtures';
import { claimAsJournaler } from './journaler';
import { claimAsViewer } from './viewer';
import { createJournaler, journalIdFromPersonPage, signInAsSteward, uniqueName } from './steward';
import { strings } from '../src/lib/strings';

/**
 * The journey `viewer-becomes-journaler` phases 1-3 add up to: a Steward promotes a Viewer to
 * also write, and the promise phase 1's copy makes out loud — "their journal will be waiting
 * the next time they open it" — actually holds, for both an already-open app (phase 3's
 * foreground refresh) and a fresh claim (phases 1-2's honest promotion screen and greeting).
 */

interface CreatedViewer {
	personId: string;
	claimUrl: string;
}

/**
 * Create a Viewer on an existing Journaler's journal through the admin API the Steward is
 * already signed in to, rather than the admin UI's create-viewer form — the plan's own
 * instruction, and it hands back the person id directly instead of requiring a second read of
 * the person page.
 */
async function createViewerViaApi(
	stewardPage: Page,
	name: string,
	journalId: string
): Promise<CreatedViewer> {
	const response = await stewardPage.request.post('/api/admin/people/viewer', {
		data: { display_name: name, journal_id: journalId, audience_ids: [] }
	});
	expect(response.ok(), 'creating the Viewer through the admin API must succeed').toBe(true);
	const body = (await response.json()) as {
		person: { id: string };
		link: { url: string };
	};
	return { personId: body.person.id, claimUrl: body.link.url };
}

/**
 * Promote somebody to also write, through the admin API rather than the promotion screen.
 *
 * Used only by the first test, and the reason is the throttle in `refreshIdentity()`: window
 * focus moving to the Steward's page fires a *real* `visibilitychange` on the reader's page, and
 * that refresh consumes the 60s window before the test's own dispatch ever runs — so the
 * assertion fails against a feature that works. The promotion *screen* is what the second and
 * third tests are about; here it is only setup, and an HTTP call moves no window.
 */
async function promoteViaApi(stewardPage: Page, personId: string): Promise<void> {
	const response = await stewardPage.request.post(`/api/admin/people/${personId}/journal`, {
		data: {}
	});
	expect(response.ok(), 'promoting through the admin API must succeed').toBe(true);
}

test('a reader promoted while their app is open sees their journal on the next foreground', async ({
	browser,
	page
}) => {
	await signInAsSteward(page);
	const journalerName = uniqueName('PromoWr');
	await createJournaler(page, journalerName);
	const journalId = await journalIdFromPersonPage(page);

	const viewerName = uniqueName('PromoRd');
	const { personId, claimUrl } = await createViewerViaApi(page, viewerName, journalId);
	const viewer = await claimAsViewer(browser, claimUrl, viewerName);

	try {
		// The reader's app is open and settled on their feed — no journal of their own yet.
		await expect(viewer.page.getByTestId('feed-empty')).toBeVisible();
		await expect(viewer.page.getByTestId('shell-switch-journal')).toHaveCount(0);
		const urlBefore = viewer.page.url();

		// The Steward promotes them while that app is still sitting open.
		await promoteViaApi(page, personId);

		// The reader's app comes to the foreground — no relaunch, no reload.
		await viewer.page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));

		await expect(viewer.page.getByTestId('shell-switch-journal')).toHaveAttribute('href', '/home');
		// No navigation happened, and the feed content already on screen is unchanged.
		expect(viewer.page.url()).toBe(urlBefore);
		await expect(viewer.page.getByTestId('feed-empty')).toBeVisible();
	} finally {
		await viewer.dispose();
	}
});

test('the Steward is told no link is needed for a reader who already has a device', async ({
	browser,
	page
}) => {
	await signInAsSteward(page);
	const journalerName = uniqueName('PromoWr2');
	await createJournaler(page, journalerName);
	const journalId = await journalIdFromPersonPage(page);

	const viewerName = uniqueName('PromoRd2');
	const { personId, claimUrl } = await createViewerViaApi(page, viewerName, journalId);
	// Claiming opens a live device session for this Viewer before the Steward ever promotes them.
	const viewer = await claimAsViewer(browser, claimUrl, viewerName);

	try {
		await page.goto(`/admin/people/${personId}`);
		await expect(page.getByTestId('give-journal-delivery')).toHaveText(
			strings.admin.giveJournalHasDevice(viewerName)
		);

		await page.getByTestId('person-give-journal').click();

		await expect(page.getByTestId('give-journal-done')).toBeVisible();
		await expect(page.getByTestId('link-url')).toHaveCount(0);
	} finally {
		await viewer.dispose();
	}
});

test('a reader with no device still gets a link, and it greets them as a writer', async ({
	browser,
	page
}) => {
	await signInAsSteward(page);
	const journalerName = uniqueName('PromoWr3');
	await createJournaler(page, journalerName);
	const journalId = await journalIdFromPersonPage(page);

	// Created but never claimed: no device exists for this person yet. The invite link this
	// mints is deliberately never redeemed — the promotion below issues its own claim link.
	const viewerName = uniqueName('PromoRd3');
	const { personId } = await createViewerViaApi(page, viewerName, journalId);

	await page.goto(`/admin/people/${personId}`);
	await expect(page.getByTestId('give-journal-delivery')).toHaveText(
		strings.admin.giveJournalNeedsDevice(viewerName)
	);

	await page.getByTestId('person-give-journal').click();
	const journalistClaimUrl = await page.getByTestId('link-url').inputValue();

	// Opened on a fresh device, exactly like the elder's own phone.
	const newWriter = await claimAsJournaler(browser, journalistClaimUrl, viewerName);
	try {
		await expect(newWriter.page).toHaveURL(/\/home$/);
	} finally {
		await newWriter.dispose();
	}
});

test('re-claiming on a device already signed in says welcome back', async ({ browser, page }) => {
	await signInAsSteward(page);
	const journalerName = uniqueName('PromoWr4');
	await createJournaler(page, journalerName);
	const journalId = await journalIdFromPersonPage(page);

	const viewerName = uniqueName('PromoRd4');
	const { personId, claimUrl } = await createViewerViaApi(page, viewerName, journalId);
	// A live session for this Viewer already exists — this is the device that will re-claim.
	const viewer = await claimAsViewer(browser, claimUrl, viewerName);

	try {
		await page.goto(`/admin/people/${personId}`);
		await page.getByTestId('person-give-journal').click();
		await expect(page.getByTestId('give-journal-done')).toBeVisible();
		// No link came with the promotion (a live device already exists), so the Steward
		// deliberately sends one anyway — the invite link issued at creation already gives this
		// person link history, so the control reads "reissue".
		const sendLink = page.getByTestId('link-reissue').or(page.getByTestId('link-issue'));
		await sendLink.click();
		const newClaimUrl = await page.getByTestId('link-url').inputValue();

		// Redeemed in the same context that is already signed in as this person — not a fresh
		// one, which is the whole point of this case.
		await viewer.page.goto(newClaimUrl);
		await expect(viewer.page.getByTestId('join-greeting')).toHaveText(
			strings.join.journalerReturningGreeting(viewerName)
		);
	} finally {
		await viewer.dispose();
	}
});
