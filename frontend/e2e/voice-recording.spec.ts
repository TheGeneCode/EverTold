import { expect, test } from './fixtures';
import { signInAsNewJournaler, warmShell } from './journaler';
import { strings } from '../src/lib/strings';

/**
 * The recorder in a real browser, with Chromium's fake microphone. Chromium only: the fake
 * device flags do not exist in WebKit, and WebKit's real microphone is a manual check
 * (phase 5 plan, Verification).
 */
test.skip(({ browserName }) => browserName !== 'chromium', 'fake mic is Chromium-only');

test.use({
	launchOptions: {
		args: ['--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream']
	}
});

test('records an answer offline and it uploads on reconnect', async ({ browser, page }) => {
	const journaler = await signInAsNewJournaler(browser, page, 'Voice');
	try {
		const app = journaler.page;
		await app.context().grantPermissions(['microphone']);
		await warmShell(app);
		await app.goto('/write?new=1');

		await app.context().setOffline(true);
		await app.getByTestId('voice-record').click();
		await expect(app.getByTestId('voice-stop')).toBeVisible();
		await app.waitForTimeout(3000);
		await app.getByTestId('voice-stop').click();

		// Safe on the phone while offline, and still there after a reload.
		await expect(app.getByTestId('pending-recording')).toHaveCount(1);
		// `/write` resumes the newest draft *with words in it* (`pickResumableDraft`), so give the
		// recording's entry a line of text; a voice-only draft is not resumed (see Open issues).
		await app.getByTestId('entry-body').fill('Telling this one aloud.');
		await expect(app.getByTestId('save-status')).toHaveText(strings.editor.savedLocally);
		await app.goto('/write');
		await expect(app.getByTestId('pending-recording')).toHaveCount(1);

		const uploaded = app.waitForResponse(
			(response) =>
				/\/api\/entries\/[^/]+\/attachments$/.test(response.url()) &&
				response.request().method() === 'POST'
		);
		await app.context().setOffline(false);
		const response = await uploaded;
		expect(response.status()).toBe(201);
		await expect(app.getByTestId('pending-recording')).toHaveCount(0);

		const entryId = /\/api\/entries\/([^/]+)\/attachments$/.exec(response.url())?.[1];
		const entry = await app.evaluate(
			async (id) => (await fetch(`/api/entries/${id}`)).json(),
			entryId
		);
		expect(entry.attachments).toHaveLength(1);
	} finally {
		await journaler.dispose();
	}
});

test('the Steward can switch recording off and on', async ({ browser, page }) => {
	const journaler = await signInAsNewJournaler(browser, page, 'Switch');
	try {
		const app = journaler.page;
		await app.context().grantPermissions(['microphone']);

		await page.goto('/admin/voice');
		const recording = page.getByTestId('switch-voice-recording');
		await expect(recording).toBeChecked();

		await recording.uncheck();
		await expect(page.getByTestId('voice-saved')).toHaveText(strings.adminVoice.saved);
		await app.goto('/write?new=1');
		await expect(app.getByTestId('entry-body')).toBeVisible();
		await expect(app.getByTestId('voice-record')).toHaveCount(0);

		await recording.check();
		await expect(page.getByTestId('voice-saved')).toHaveText(strings.adminVoice.saved);
		await app.reload();
		await expect(app.getByTestId('voice-record')).toBeVisible();
	} finally {
		await journaler.dispose();
	}
});
