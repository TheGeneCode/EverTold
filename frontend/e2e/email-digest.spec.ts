import type { APIRequestContext } from '@playwright/test';
import { expect, test } from './fixtures';
import { claimAsJournaler } from './journaler';
import { createJournaler, createViewerLink, signInAsSteward, uniqueName } from './steward';
import { claimViewerOn, publishEntry, reloadUntil } from './viewer';

/**
 * The phase's proof: a Steward emails an invite, the digest sweep and email worker run against
 * the dev file mailbox (`GET /api/dev/mailbox`, `POST /api/dev/run-jobs` — see
 * `playwright.config.ts` for the env this suite runs the backend under), and a reader follows
 * both the invite and the digest all the way to what they were invited to read — including
 * turning it back off with no session at all.
 *
 * Modelled on `viewer-family-loop.spec.ts`: one flowing test rather than several independent
 * ones, because each step's setup is the previous step's assertion.
 */

interface MailboxMessage {
	to: string;
	subject: string;
	text: string;
	written_at: string;
}

/**
 * The sweep's `now`: exactly the digest moment the e2e servers are configured with (UTC
 * midnight two days after the run started — see `EVERTOLD_E2E_DIGEST_AT` in
 * `playwright.config.ts`). Sweeping *at* the moment means the tick never skips with "not yet",
 * and the seven-day window ending there covers every entry this run publishes, whatever the
 * time of day and even across UTC midnight. Do not derive it from the wall clock here: the
 * server's configured weekday was fixed when the run started, not when this test runs.
 */
function digestSafeNow(): string {
	const at = process.env.EVERTOLD_E2E_DIGEST_AT;
	expect(at, 'EVERTOLD_E2E_DIGEST_AT is set by playwright.config.ts').toBeTruthy();
	return at as string;
}

/** One synchronous sweep of the digest queue and the email worker — see `api/dev.py::run_jobs`.
 * Never `waitForTimeout` on the real schedulers, which this suite runs with off (cadence,
 * digest) or on but irrelevant (mail worker interval far longer than any test). */
async function runJobs(request: APIRequestContext): Promise<void> {
	const response = await request.post('/api/dev/run-jobs', { data: { now: digestSafeNow() } });
	expect(response.ok(), 'POST /api/dev/run-jobs').toBeTruthy();
}

async function mailbox(request: APIRequestContext): Promise<MailboxMessage[]> {
	const response = await request.get('/api/dev/mailbox?limit=200');
	expect(response.ok(), 'GET /api/dev/mailbox').toBeTruthy();
	return response.json();
}

/** Poll the mailbox until `find` matches, then return that message. Bounded poll, never a bare
 * sleep — the same waiting rule `viewer.ts::reloadUntil` states for cross-context hand-offs. */
async function waitForMail(
	request: APIRequestContext,
	find: (message: MailboxMessage) => boolean,
	timeout = 20_000
): Promise<MailboxMessage> {
	let found: MailboxMessage | undefined;
	await expect
		.poll(
			async () => {
				found = (await mailbox(request)).find(find);
				return found !== undefined;
			},
			{ timeout }
		)
		.toBe(true);
	return found as MailboxMessage;
}

/**
 * Trigger the sweep and poll the mailbox for a match, re-triggering the sweep on every
 * attempt rather than once up front.
 *
 * `save(page, 'family')` awaits the publish op's own round trip before showing "Saved" on
 * screen, but that confirmation racing a *separate* connection's very next read is still
 * possible — the assemble-and-queue window `runJobs` drives is idempotent (the ISO-week
 * dedupe key is the same guard that makes `runJobs` itself safe to call any number of times),
 * so retrying it here is free and closes that race rather than papering over it with a delay.
 */
async function waitForDigest(
	request: APIRequestContext,
	find: (message: MailboxMessage) => boolean,
	timeout = 20_000
): Promise<MailboxMessage> {
	let found: MailboxMessage | undefined;
	await expect
		.poll(
			async () => {
				await runJobs(request);
				found = (await mailbox(request)).find(find);
				return found !== undefined;
			},
			{ timeout }
		)
		.toBe(true);
	return found as MailboxMessage;
}

/** The first URL in `text` matching `pattern`, or fail with the body attached — regexing an
 * email's plaintext part is the whole mailbox contract (`mail/templates/base.txt.j2` puts the
 * action URL and, where present, the unsubscribe URL each on their own line). */
function extractUrl(text: string, pattern: RegExp): string {
	const match = text.match(pattern);
	expect(match, `expected ${pattern} in mail body:\n${text}`).not.toBeNull();
	return (match as RegExpMatchArray)[0];
}

test('a Steward emails an invite, Ruth gets a digest, reads it, and can unsubscribe with no session', async ({
	browser,
	page,
	request
}) => {
	test.slow();

	// 1. Steward creates Mary (Journaler) and Ruth (Viewer, with an address), and emails Ruth
	//    her invite link from Ruth's own person page (`link-send-email`).
	await signInAsSteward(page);
	const maryName = uniqueName('DigMary');
	const maryLink = await createJournaler(page, maryName);

	await page.goto('/admin');
	const ruthName = uniqueName('DigRuth');
	await createViewerLink(page, ruthName, maryName);
	// `createViewerLink` leaves the Steward on Ruth's own person page, showing the just-issued
	// link (`{#if fresh}`) rather than the send-by-email control — `fresh` is a one-time,
	// read-and-clear piece of state (`takeIssued`), so a reload switches to the `{:else}`
	// branch that carries `link-send-email`.
	const ruthEmail = `${ruthName.toLowerCase()}@example.test`;
	await page.getByTestId('person-email').fill(ruthEmail);
	await page.getByTestId('person-email').blur();
	await page.reload();
	await expect(page.getByTestId('link-send-email')).toBeEnabled();
	await page.getByTestId('link-send-email').click();
	await expect(page.getByTestId('link-emailed')).toBeVisible();

	// A second Viewer, on a journal nothing is ever published to — the never-empty rule's
	// setup. Created now so she is already a candidate every time the sweep below runs.
	const emptyJournalerName = uniqueName('DigEmpty');
	await page.goto('/admin');
	await createJournaler(page, emptyJournalerName);
	await page.goto('/admin');
	const noraName = uniqueName('DigNora');
	await createViewerLink(page, noraName, emptyJournalerName);
	const noraEmail = `${noraName.toLowerCase()}@example.test`;
	await page.getByTestId('person-email').fill(noraEmail);
	await page.getByTestId('person-email').blur();

	// 2. The invite mail is only queued by the endpoint above — drive the worker, then read it
	//    back and follow the /join link it carries.
	await runJobs(request);
	const invite = await waitForMail(request, (message) => message.to === ruthEmail);
	const joinUrl = extractUrl(invite.text, /https?:\/\/\S+\/join#\S+/);

	const ruth = await browser.newContext();
	try {
		const ruthPage = await ruth.newPage();
		await claimViewerOn(ruthPage, joinUrl);

		// 3. Mary claims her own link and publishes an entry with a distinctive title.
		const mary = await claimAsJournaler(browser, maryLink, maryName);
		try {
			const title = `The kitchen radio — ${uniqueName('dig')}`;
			await publishEntry(mary.page, title, 'It only ever got one station, and that was fine.');

			// 4. Sweep again: this queues (and this call also sends) Ruth's digest. Nora stays
			//    silent — her journal has nothing published to it, so `assemble()` returns no
			//    items for her and the never-empty rule suppresses the job before it is ever
			//    queued.
			//
			// Counts below are scoped to Ruth's own (unique-per-run) address rather than the
			// mailbox's raw length: `fullyParallel` shares one server and one mailbox directory
			// across every spec file, and mail is on suite-wide, so an unrelated spec's mail
			// landing between two snapshots must not read as a dedupe failure here.
			const ruthMailCount = (messages: MailboxMessage[]) =>
				messages.filter((message) => message.to === ruthEmail).length;
			const before = await mailbox(request);
			const digest = await waitForDigest(
				request,
				(message) => message.to === ruthEmail && message.subject === 'A new story from your family'
			);
			expect(
				(await mailbox(request)).some((message) => message.to === noraEmail),
				'an empty week must send nothing'
			).toBe(false);

			// 5. Follow the digest's entry link and see Mary's title. `/read/[id]` is
			//    mirror-only (a Dexie snapshot taken on mount, not reactive to a later pull),
			//    so a single `goto` can outrace the sync cycle it kicks off — `reloadUntil` is
			//    the same wait every cross-context hand-off in these specs uses.
			const entryUrl = extractUrl(digest.text, /https?:\/\/\S+\/read\/\S+/);
			const entry = await reloadUntil(ruthPage, entryUrl, (target) =>
				target.getByTestId('viewer-entry-read')
			);
			await expect(entry).toContainText(title);

			// 6. Never-empty and the ISO-week dedupe together: running the sweep again with
			//    nothing new must not queue or send Ruth a second digest.
			const afterFirstDigest = await mailbox(request);
			await runJobs(request);
			const afterSecondSweep = await mailbox(request);
			expect(ruthMailCount(afterSecondSweep)).toBe(ruthMailCount(afterFirstDigest));
			expect(ruthMailCount(afterFirstDigest)).toBeGreaterThan(ruthMailCount(before));

			// 7. Unsubscribe end to end: a fresh context with no cookies at all follows the
			//    digest's own unsubscribe link.
			const unsubscribeUrl = extractUrl(
				digest.text,
				/https?:\/\/\S+\/unsubscribe\?kind=digest#\S+/
			);
			const stranger = await browser.newContext();
			try {
				const strangerPage = await stranger.newPage();
				await strangerPage.goto(unsubscribeUrl);
				await expect(strangerPage.getByTestId('unsubscribe-done')).toBeVisible();
			} finally {
				await stranger.close();
			}

			// Ruth's own signed-in device sees the toggle flip: opening Settings re-fetches
			// preferences from the server rather than trusting whatever it last cached. Waiting
			// for the email field to populate first proves the fetch has actually landed —
			// the digest checkbox starts unchecked by default, so asserting against it before
			// the fetch resolves would pass for the wrong reason.
			await ruthPage.goto('/feed');
			await ruthPage.getByTestId('settings-open').click();
			await expect(ruthPage.getByTestId('settings-email')).toHaveValue(ruthEmail);
			await expect(ruthPage.getByTestId('settings-notify-digest')).not.toBeChecked();
		} finally {
			await mary.dispose();
		}
	} finally {
		await ruth.close();
	}
});

test('a nudge deep link on a signed-out device explains itself, never a password screen', async ({
	browser
}) => {
	const context = await browser.newContext();
	try {
		const page = await context.newPage();
		await page.goto('/write?prompt=does-not-exist');

		await expect(page.getByTestId('needs-link')).toBeVisible();
		expect(await page.locator('input[type="password"]').count()).toBe(0);
	} finally {
		await context.close();
	}
});
