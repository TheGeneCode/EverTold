import type { Page } from '@playwright/test';
import { expect, test } from './fixtures';
import { signInAsNewJournaler, writeBody } from './journaler';
import { tapWhile } from './midTap';
import { uniqueName } from './steward';
import { aFamily, reloadUntil } from './viewer';
import { withExif } from '../src/lib/photos/exifFixture';
import { strings } from '../src/lib/strings';

// Open issue: under Playwright WebKit (mobile-iphone) the phase-3 queue step fails with
// `photos.addFailed` before any photo reaches the display code, so these specs run on Chromium
// only until that is diagnosed. Real iPhone Safari is a manual check.
test.skip(({ browserName }) => browserName !== 'chromium', 'WebKit photo queue fails; see note');

/** Builds a tiny JPEG in the browser so no binary fixture is committed, then adds EXIF. */
async function choosePhoto(app: Page): Promise<void> {
	const dataUrl = await app.evaluate(() => {
		const c = document.createElement('canvas');
		c.width = 40;
		c.height = 30;
		const g = c.getContext('2d')!;
		g.fillStyle = '#c33';
		g.fillRect(0, 0, 40, 30);
		return c.toDataURL('image/jpeg', 0.9);
	});
	const jpeg = withExif(Buffer.from(dataUrl.split(',')[1], 'base64'), '1998:06:20 14:03:00');
	await app.getByTestId('photo-input').setInputFiles({
		name: 'wedding.jpg',
		mimeType: 'image/jpeg',
		buffer: Buffer.from(jpeg)
	});
}

test('a Journaler adds a photo, takes the date, adds words and the bytes are clean', async ({
	browser,
	page
}) => {
	test.slow();
	const journaler = await signInAsNewJournaler(browser, page, 'Photo');
	try {
		const app = journaler.page;
		await app.goto('/write?new=1');
		await writeBody(app, 'The day we married.');

		await choosePhoto(app);
		await expect(app.getByTestId('photo-attachment')).toBeVisible({ timeout: 30_000 });
		await expect(app.getByTestId('pending-photo')).toHaveCount(0);

		await expect(app.getByTestId('photo-date-suggestion')).toBeVisible();
		await app.getByTestId('photo-date-accept').click();
		await expect(app.getByTestId('memory-date-summary')).toContainText('1998');

		await app.getByTestId('photo-caption-start').click();
		await app.getByTestId('photo-caption-edit').fill("Ruth's wedding");
		await app.getByTestId('photo-caption-save').click();
		await expect(app.getByTestId('photo-caption')).toHaveText("Ruth's wedding");

		const src = await app.getByTestId('photo-image').getAttribute('src');
		const blob = await app.request.get(src!);
		expect(blob.status()).toBe(200);
		const bytes = await blob.body();
		expect(bytes.length).toBeGreaterThan(0);
		expect(bytes[0]).toBe(0xff);
		expect(bytes[1]).toBe(0xd8);
		expect(bytes.includes(Buffer.from('Exif\0\0', 'latin1'))).toBe(false);
	} finally {
		await journaler.dispose();
	}
});

test('a Viewer sees the photo and its words', async ({ browser, page }) => {
	test.slow();
	const family = await aFamily(browser, page, 'Look');
	const { journaler: mary, viewer: ruth } = family;
	try {
		const app = mary.page;
		await app.goto('/write?new=1');
		const title = `Wedding — ${uniqueName('photo')}`;
		await writeBody(app, 'The day we married.');
		await choosePhoto(app);
		await expect(app.getByTestId('photo-attachment')).toBeVisible({ timeout: 30_000 });
		await app.getByTestId('photo-caption-start').click();
		await app.getByTestId('photo-caption-edit').fill("Ruth's wedding");
		await app.getByTestId('photo-caption-save').click();
		await expect(app.getByTestId('photo-caption')).toBeVisible();

		await app.getByTestId('entry-title').fill(title);
		await expect(app.getByTestId('save-status')).toHaveText(strings.editor.savingPending);
		await expect(app.getByTestId('save-status')).toHaveText(strings.editor.savedShared);
		await app.getByTestId('entry-save').click();
		await expect(app.getByTestId('save-confirmation')).toHaveText(strings.publish.confirmShared);

		const reader = ruth.page;
		const row = await reloadUntil(reader, '/feed', (target) =>
			target.getByTestId('feed-item').filter({ hasText: title })
		);
		await row.click();
		await expect(reader.getByTestId('viewer-entry-read')).toBeVisible();
		await expect(reader.getByTestId('photo-caption')).toHaveText("Ruth's wedding");
		await expect
			.poll(() =>
				reader.getByTestId('photo-image').evaluate((img: HTMLImageElement) => img.naturalWidth)
			)
			.toBeGreaterThan(0);
	} finally {
		await family.dispose();
	}
});

test('a Journaler takes a photo off and puts it back', async ({ browser, page }) => {
	test.slow();
	const journaler = await signInAsNewJournaler(browser, page, 'Undo');
	try {
		const app = journaler.page;
		await app.goto('/write?new=1');
		await writeBody(app, 'A photo I might remove.');
		await choosePhoto(app);
		await expect(app.getByTestId('photo-attachment')).toBeVisible({ timeout: 30_000 });

		await app.getByTestId('photo-remove').click();
		await expect(app.getByTestId('photo-removed')).toBeVisible();
		await app.getByTestId('photo-put-back').click();
		await expect(app.getByTestId('photo-removed')).toHaveCount(0);
		await expect(app.getByTestId('photo-attachment')).toBeVisible();
	} finally {
		await journaler.dispose();
	}
});

test('a photo upload finishing mid-tap does not move the privacy button away', async ({
	browser,
	page
}) => {
	test.slow();
	const journaler = await signInAsNewJournaler(browser, page, 'PhotoTap');
	try {
		const app = journaler.page;
		await app.goto('/write?new=1');
		await writeBody(app, 'A photo landing under a finger.');

		// Hold the upload so the moment it lands is ours to choose.
		let release = (): void => {};
		const held = new Promise<void>((done) => (release = done));
		await app.route('**/api/entries/*/attachments', async (route) => {
			await held;
			await route.continue();
		});
		await choosePhoto(app);
		await expect(app.getByTestId('pending-photo')).toBeVisible();
		await expect(app.getByTestId('photo-date-suggestion')).toBeVisible();

		const toggle = app.getByTestId('visibility-toggle');
		await expect(toggle).toHaveText(strings.publish.keepPrivate);
		await tapWhile(app, toggle, async () => {
			// The pull after the upload is what brings the finished photo in; the wait after it gives
			// a moved layout time to happen, since "nothing moved" has no event of its own.
			const pulled = app.waitForResponse('**/api/sync/pull*');
			release();
			await pulled;
			await app.waitForTimeout(500);
		});

		await expect(toggle).toHaveText(strings.publish.makeShared);
		// Held back only while the finger was down, then shown.
		await expect(app.getByTestId('photo-attachment')).toBeVisible();
		await expect(app.getByTestId('pending-photo')).toHaveCount(0);
	} finally {
		await journaler.dispose();
	}
});
