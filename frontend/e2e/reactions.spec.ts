import { expect, test } from '@playwright/test';
import { aFamily, publishEntry, reloadUntil, signInAsNewViewer } from './viewer';
import { openOnlyEntry, warmShell } from './journaler';
import { uniqueName } from './steward';
import { strings } from '../src/lib/strings';

/**
 * Reaction sentence end-to-end: the elder reads their family's reactions as plain-English
 * sentences, never bare emoji. Two scenarios: the reaction lifecycle (send, survive offline, withdraw),
 * and the guarantee that no emoji appears without a label.
 */

test('the elder reads reactions, sees them survive offline, and sees them withdrawn', async ({
	browser,
	page
}) => {
	test.slow();
	// Same constraint as offline.spec.ts / edge-states.spec.ts: context.setOffline + a reload
	// (step 5 below) is not reliable in WebKit under Playwright — 'page.reload: WebKit
	// encountered an internal error', reproduced consistently in isolation, not a contention
	// artifact. Reaction display/withdraw itself is still covered on both engines by the
	// non-offline tests in this file; only the offline-persistence step is Chromium-only.
	test.skip(test.info().project.name !== 'desktop-chromium', 'context.setOffline needs Chromium');

	const family = await aFamily(browser, page, 'React');
	try {
		await warmShell(family.journaler.page);

		// 1. Journaler publishes an entry
		const title = `Memory — ${uniqueName('reaction')}`;
		const body = 'Something the family would want to react to.';
		await publishEntry(family.journaler.page, title, body);

		// 2. Viewer opens the entry from the feed and sends a heart reaction
		await reloadUntil(family.viewer.page, '/feed', (t) =>
			t.getByTestId('feed-item').filter({ hasText: title })
		);
		await family.viewer.page.getByTestId('feed-item').filter({ hasText: title }).click();
		await expect(family.viewer.page.getByTestId('viewer-entry-read')).toBeVisible();

		const heartButton = family.viewer.page.getByTestId('reaction-0');
		await heartButton.click();
		await expect(heartButton).toHaveAttribute('aria-pressed', 'true');

		// 3. Journaler opens the entry and waits for the reaction sentence to appear
		await family.journaler.page.goto('/journal');
		await openOnlyEntry(family.journaler.page);
		const entryPath = new URL(family.journaler.page.url()).pathname;

		await reloadUntil(family.journaler.page, entryPath, (t) => t.getByTestId('entry-reactions'));

		const expectedSentence = strings.reactions.sentence(family.viewer.name, 'a heart ❤️');
		await expect(family.journaler.page.getByTestId('reaction-sentence')).toContainText(
			expectedSentence
		);

		// 4. Journaler also sees it on /home
		await reloadUntil(family.journaler.page, '/home', (t) => t.getByTestId('home-reactions'));
		await expect(family.journaler.page.getByTestId('reaction-sentence')).toContainText(
			family.viewer.name
		);

		// 5. Journaler goes offline and reloads — reaction sentence persists
		await family.journaler.page.context().setOffline(true);
		await family.journaler.page.reload();
		await family.journaler.page.goto(entryPath);

		await expect(family.journaler.page.getByTestId('entry-reactions')).toBeVisible();
		await expect(family.journaler.page.getByTestId('reaction-sentence')).toContainText(
			expectedSentence
		);
		await expect(family.journaler.page.getByTestId('entry-read-error')).toHaveCount(0);

		// Back online
		await family.journaler.page.context().setOffline(false);

		// 6. Viewer withdraws the reaction by clicking the pressed button again
		await expect(family.viewer.page.getByTestId('reaction-0')).toHaveAttribute(
			'aria-pressed',
			'true'
		);
		await family.viewer.page.getByTestId('reaction-0').click();
		await expect(family.viewer.page.getByTestId('reaction-0')).toHaveAttribute(
			'aria-pressed',
			'false'
		);

		// 7. Journaler polls until the reaction sentence is gone
		await expect
			.poll(
				async () => {
					await family.journaler.page.reload();
					return family.journaler.page.getByTestId('reaction-sentence').count();
				},
				{ timeout: 45_000 }
			)
			.toBe(0);

		// The reactions section itself is also gone when there are zero sentences
		await expect(family.journaler.page.getByTestId('entry-reactions')).toHaveCount(0);
	} finally {
		await family.dispose();
	}
});

test('the elder never sees a bare emoji', async ({ browser, page }) => {
	const family = await aFamily(browser, page, 'Emoji');
	try {
		// 1. Journaler publishes an entry
		const title = `Memory — ${uniqueName('emoji')}`;
		const body = 'A story worth reacting to.';
		await publishEntry(family.journaler.page, title, body);

		// 2. Viewer opens the entry from the feed
		await reloadUntil(family.viewer.page, '/feed', (t) =>
			t.getByTestId('feed-item').filter({ hasText: title })
		);
		await family.viewer.page.getByTestId('feed-item').filter({ hasText: title }).click();
		await expect(family.viewer.page.getByTestId('viewer-entry-read')).toBeVisible();

		// 3. Viewer opens the emoji palette and clicks the bicycle emoji
		await family.viewer.page.getByTestId('reaction-more').click();
		await family.viewer.page.getByLabel(strings.reactions.send('🚲')).click();

		// 4. Journaler opens the entry and asserts the reaction reads as "a bicycle 🚲", never bare
		await family.journaler.page.goto('/journal');
		await openOnlyEntry(family.journaler.page);
		const entryPath = new URL(family.journaler.page.url()).pathname;

		await reloadUntil(family.journaler.page, entryPath, (t) => t.getByTestId('entry-reactions'));

		const expectedSentence = strings.reactions.sentence(family.viewer.name, 'a bicycle 🚲');
		await expect(family.journaler.page.getByTestId('reaction-sentence')).toContainText(
			expectedSentence
		);
	} finally {
		await family.dispose();
	}
});

test('a viewer sees their own reaction named back to them, and taking it back removes both the line and the pressed state', async ({
	browser,
	page
}) => {
	test.slow();
	const family = await aFamily(browser, page, 'Own');
	try {
		const title = `Memory — ${uniqueName('own')}`;
		const body = 'A story one reader will react to on their own screen.';
		await publishEntry(family.journaler.page, title, body);

		await reloadUntil(family.viewer.page, '/feed', (t) =>
			t.getByTestId('feed-item').filter({ hasText: title })
		);
		await family.viewer.page.getByTestId('feed-item').filter({ hasText: title }).click();
		await expect(family.viewer.page.getByTestId('viewer-entry-read')).toBeVisible();

		// 1. Tap the default heart: it shows pressed, and "You sent a heart ❤️" is pinned above it.
		const heartButton = family.viewer.page.getByTestId('reaction-0');
		await heartButton.click();
		await expect(heartButton).toHaveAttribute('aria-pressed', 'true');
		await expect(
			family.viewer.page.locator('[data-testid="reaction-sentence"][data-mine="true"]')
		).toHaveText(`${strings.reactions.you} sent a heart ❤️`);

		// 2. Tap it again: both the pressed state and the "You sent…" line disappear.
		await heartButton.click();
		await expect(heartButton).toHaveAttribute('aria-pressed', 'false');
		await expect(
			family.viewer.page.locator('[data-testid="reaction-sentence"][data-mine="true"]')
		).toHaveCount(0);

		// 3. Send a non-default emoji from "More…": its palette button shows pressed, and the
		//    line reads "You sent a bicycle 🚲" — never a bare glyph.
		await family.viewer.page.getByTestId('reaction-more').click();
		const bikeButton = family.viewer.page.getByTestId('reaction-palette-🚲');
		await bikeButton.click();
		await expect(bikeButton).toHaveAttribute('aria-pressed', 'true');
		await expect(
			family.viewer.page.locator('[data-testid="reaction-sentence"][data-mine="true"]')
		).toHaveText(`${strings.reactions.you} sent a bicycle 🚲`);
	} finally {
		await family.dispose();
	}
});

test("a viewer sees another viewer's reaction, and their own line is absent until they react", async ({
	browser,
	page
}) => {
	test.slow();
	const family = await aFamily(browser, page, 'Cross');
	try {
		const title = `Memory — ${uniqueName('cross')}`;
		const body = 'A story two readers will both see reactions on.';
		await publishEntry(family.journaler.page, title, body);

		// Viewer 1 opens the entry and sends a heart.
		await reloadUntil(family.viewer.page, '/feed', (t) =>
			t.getByTestId('feed-item').filter({ hasText: title })
		);
		await family.viewer.page.getByTestId('feed-item').filter({ hasText: title }).click();
		await expect(family.viewer.page.getByTestId('viewer-entry-read')).toBeVisible();
		await family.viewer.page.getByTestId('reaction-0').click();
		await expect(family.viewer.page.getByTestId('reaction-0')).toHaveAttribute(
			'aria-pressed',
			'true'
		);

		// A second Viewer joins the same journal after the fact.
		const viewer2 = await signInAsNewViewer(
			browser,
			family.steward,
			family.journalerName,
			'Cross2'
		);
		try {
			const entryRow = await reloadUntil(viewer2.page, '/feed', (t) =>
				t.getByTestId('feed-item').filter({ hasText: title })
			);
			await entryRow.click();
			await expect(viewer2.page.getByTestId('viewer-entry-read')).toBeVisible();

			// Viewer 1's name and reaction are listed; Viewer 2's own line is absent until they react.
			const expectedSentence = strings.reactions.sentence(family.viewer.name, 'a heart ❤️');
			await expect(viewer2.page.getByTestId('entry-reactions')).toContainText(expectedSentence);
			await expect(
				viewer2.page.locator('[data-testid="reaction-sentence"][data-mine="true"]')
			).toHaveCount(0);

			// Once Viewer 2 reacts too, their own line pins to the top.
			await viewer2.page.getByTestId('reaction-1').click();
			await expect(
				viewer2.page.locator('[data-testid="reaction-sentence"]').first()
			).toHaveAttribute('data-mine', 'true');
		} finally {
			await viewer2.dispose();
		}
	} finally {
		await family.dispose();
	}
});
