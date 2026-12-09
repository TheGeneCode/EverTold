import { expect, test } from './fixtures';
import { E2E_TRANSCRIBER_TOKEN } from './instances';
import { signInAsNewJournaler, warmShell, writeBody } from './journaler';
import { uniqueName } from './steward';
import { aFamily, reloadUntil } from './viewer';
import { strings } from '../src/lib/strings';

const SPOKEN_WORDS = 'We had a little house by the river.';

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

test('a viewer hears the recording and reads its words', async ({ browser, page }) => {
	test.slow();
	const family = await aFamily(browser, page, 'Hear');
	const { journaler: mary, viewer: ruth } = family;
	try {
		const app = mary.page;
		await app.context().grantPermissions(['microphone']);
		await app.goto('/write?new=1');

		const uploaded = app.waitForResponse(
			(response) =>
				/\/api\/entries\/[^/]+\/attachments$/.test(response.url()) &&
				response.request().method() === 'POST'
		);
		await app.getByTestId('voice-record').click();
		await expect(app.getByTestId('voice-stop')).toBeVisible();
		await app.waitForTimeout(2000);
		await app.getByTestId('voice-stop').click();
		const response = await uploaded;
		expect(response.status()).toBe(201);
		const attachmentId = ((await response.json()) as { id: string }).id;

		// Play the transcriber: claim jobs (this instance may hold a sibling test's too) and answer
		// each one, until the recording under test has its words.
		const auth = { Authorization: `Bearer ${E2E_TRANSCRIBER_TOKEN}` };
		let answered = false;
		for (let i = 0; i < 10 && !answered; i++) {
			const claim = await page.request.post('/api/transcriber/claim', { headers: auth });
			if (claim.status() === 204) break;
			expect(claim.status()).toBe(200);
			const job = (await claim.json()) as { attachment_id: string; lease_id: string };
			const result = await page.request.post(`/api/transcriber/jobs/${job.attachment_id}/result`, {
				headers: auth,
				data: { lease_id: job.lease_id, transcript: SPOKEN_WORDS }
			});
			expect(result.status()).toBe(204);
			answered = job.attachment_id === attachmentId;
		}
		expect(answered).toBe(true);

		const title = `Heard aloud — ${uniqueName('voice')}`;
		// Body first, then title, each waited on — see `writeStory` in viewer.ts for why.
		await writeBody(app, 'Telling this one aloud.');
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
		await expect(reader.getByTestId('audio-player')).toHaveAttribute(
			'src',
			`/api/attachments/${attachmentId}/blob`
		);
		await expect(reader.getByTestId('audio-words')).toHaveText(SPOKEN_WORDS);
	} finally {
		await family.dispose();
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
