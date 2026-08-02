import { expect, test, type Browser, type Page } from '@playwright/test';
import { signInAsNewJournaler, warmShell, writeOffline } from './journaler';
import { uniqueName } from './steward';
import { aFamily, publishEntry, reloadUntil, type Family } from './viewer';
import { strings } from '../src/lib/strings';

/**
 * The headline claim of this whole feature, proven in a real browser: an elder can write with
 * no connection, close the app, come back, and lose nothing.
 *
 * Chromium only. `context.setOffline` plus service-worker registration is not reliable in
 * WebKit under Playwright, and a flaky version of this spec is worse than none — it would
 * teach us to ignore the one test that guards against losing a memory.
 */
test.skip(
	({ browserName }) => browserName !== 'chromium',
	'context.setOffline + service workers need Chromium'
);

/** Settings -> Refresh now: wipe the mirror and re-pull from cursor 0. */
async function refreshFromServer(page: Page): Promise<void> {
	await page.getByTestId('settings-open').click();
	await page.getByTestId('settings-refresh').click();
	await expect(page.getByTestId('settings-refresh-done')).toBeVisible();
	await page.getByTestId('settings-close').click();
}

test('two entries written offline survive an offline reload and share exactly once', async ({
	browser,
	page
}) => {
	const journaler = await signInAsNewJournaler(browser, page, 'Off');
	try {
		const app = journaler.page;
		await warmShell(app);

		await app.context().setOffline(true);

		await writeOffline(app, `The summer we drove to the coast — ${uniqueName('coast')}`);
		await writeOffline(app, `Grandad and the broken clock — ${uniqueName('clock')}`);

		// Reload while STILL offline. This is the assertion that the shell is cached and the
		// mirror is durable, not merely that one tab held state in memory.
		await app.reload();
		await app.goto('/journal');
		await expect(app.getByTestId('journal-entry')).toHaveCount(2);

		await app.context().setOffline(false);
		await app.goto('/journal');
		await expect(app.getByTestId('journal-entry')).toHaveCount(2);

		// "Exactly once" server-side. A second signed-in context is impossible (claim links are
		// single-use), so instead throw the mirror away and rebuild it from cursor 0 — after
		// which a count of 2 can only have come from the server.
		await refreshFromServer(app);
		await expect(app.getByTestId('journal-entry')).toHaveCount(2);
	} finally {
		await journaler.dispose();
	}
});

test('going offline never shows an error or a dialog', async ({ browser, page }) => {
	const journaler = await signInAsNewJournaler(browser, page, 'Quiet');
	try {
		const app = journaler.page;
		await warmShell(app);

		// §11/§13 absolute: offline is a status, never a dialog and never an error screen.
		// Dismissed rather than merely recorded — an unanswered dialog blocks the page, which
		// would turn the very failure this asserts against into an unreadable timeout.
		const dialogs: string[] = [];
		app.on('dialog', (dialog) => {
			dialogs.push(dialog.message());
			void dialog.dismiss();
		});

		await app.context().setOffline(true);

		for (const path of ['/home', '/write', '/journal']) {
			await app.goto(path);
			await expect(app.getByTestId('boot-error')).toHaveCount(0);
			await expect(app.getByTestId('write-error')).toHaveCount(0);
			await expect(app.getByTestId('journal-error')).toHaveCount(0);
			await expect(app.getByTestId('save-error')).toHaveCount(0);
			await expect(app.getByText(strings.editor.savingFailed)).toHaveCount(0);
		}
		expect(dialogs).toEqual([]);
	} finally {
		await journaler.dispose();
	}
});

test('the chip says saved-on-device offline and flips to shared on reconnect', async ({
	browser,
	page
}) => {
	const journaler = await signInAsNewJournaler(browser, page, 'Chip');
	try {
		const app = journaler.page;
		await warmShell(app);

		await app.context().setOffline(true);
		await writeOffline(app, `Airplane mode — ${uniqueName('quiet')}`);
		await expect(app.getByTestId('save-status')).toHaveText(strings.editor.savedLocally);

		// Reconnect and stay put. This is the moment as the writer experiences it: they finish
		// a story on a train, the signal comes back, and the chip corrects itself with no tap.
		//
		// Deliberately no navigation in between. Navigating while a push is in flight strands
		// that op's claim for CLAIM_TIMEOUT_MS (the tab dies before `recordFailure` can release
		// it), so the flip would be up to a minute away for reasons that have nothing to do
		// with what this test is about. See the phase notes.
		await app.context().setOffline(false);
		await expect(app.getByTestId('save-status')).toHaveText(strings.editor.savedShared, {
			timeout: 20_000
		});
	} finally {
		await journaler.dispose();
	}
});

test('a stale base_rev produces a notice, and keep-both keeps both stories', async ({
	browser,
	page,
	playwright
}) => {
	const journaler = await signInAsNewJournaler(browser, page, 'Race');
	try {
		const app = journaler.page;
		await warmShell(app);

		// 1. Write online, so the server has stamped a rev the app knows about.
		await app.goto('/write');
		await app.getByTestId('entry-body').fill('the original');
		await expect(app.getByTestId('save-status')).toHaveText(strings.editor.savedShared);

		await app.goto('/journal');
		await app.getByRole('link', { name: strings.journal.open }).first().click();
		await expect(app.getByTestId('entry-read')).toBeVisible();
		const entryId = new URL(app.url()).pathname.split('/').pop() as string;

		// 2. Offline, edit it. The op sits in the outbox carrying the pre-edit base_rev.
		await app.context().setOffline(true);
		await app.goto(`/entries/${entryId}/edit`);
		await app.getByTestId('entry-body').fill('version A');
		await expect(app.getByTestId('save-status')).toHaveText(strings.editor.savedLocally);

		// 3. Advance the server's rev behind the app's back. A separate API context, not the
		// browser's — the browser context is offline, and this stands in for the second device
		// a single-use claim link makes impossible to have.
		const api = await playwright.request.newContext({
			baseURL: 'http://127.0.0.1:8173',
			storageState: await app.context().storageState()
		});
		const patched = await api.patch(`/api/entries/${entryId}`, { data: { body: 'version B' } });
		expect(patched.ok(), await patched.text()).toBe(true);
		await api.dispose();

		// 4. Reconnect. The queued push carries a base_rev the server has moved past.
		await app.context().setOffline(false);
		await app.goto('/journal');

		// 5. The notice, then the resolution screen with BOTH bodies in full.
		await expect(app.getByTestId('conflict-notice')).toBeVisible();
		await app.getByTestId('conflict-notice-action').click();
		await expect(app.getByTestId('conflict-version-kept')).toContainText('version B');
		await expect(app.getByTestId('conflict-version-other')).toContainText('version A');

		await app.getByTestId('conflict-keep-both').click();
		await expect(app.getByTestId('conflict-done')).toHaveText(strings.conflicts.doneKeptBoth);

		// 6. Both stories are in the journal, tellable apart, and the notice is gone.
		await app.goto('/journal');
		await expect(app.getByTestId('journal-entry')).toHaveCount(2);
		await expect(
			app.getByTestId('journal-entry').filter({ hasText: '(second version)' })
		).toHaveCount(1);
		await expect(app.getByTestId('conflict-notice')).toHaveCount(0);
	} finally {
		await journaler.dispose();
	}
});

/**
 * The same promise, kept for the other half of the family: a reader on a train can still read
 * what is already on their phone, and a question they type there is not lost waiting for a bar
 * of signal.
 *
 * The reading side is where "offline" is easiest to get wrong, because nothing on these screens
 * looks like it needs a network — `/feed`, `/journals/[id]` and `/read/[id]` are Dexie queries,
 * and that is exactly the point (§13: offline is a status, never a mode).
 */

/** A published memory, opened once online by a reader whose shell is already cached. */
async function aReaderMidStory(
	browser: Browser,
	page: Page,
	prefix: string
): Promise<{ family: Family; title: string; body: string }> {
	const family = await aFamily(browser, page, prefix);
	const title = `The station platform — ${uniqueName('memory')}`;
	const body = 'We waited two hours and neither of us minded in the slightest.';
	await publishEntry(family.journaler.page, title, body);

	const reader = family.viewer.page;
	// Warmed on the Viewer's own first screen, not the Journaler's: the offline navigation
	// fallback is the shell this identity will actually be asked to use.
	await warmShell(reader, '/feed');
	const row = await reloadUntil(reader, '/feed', (target) =>
		target.getByTestId('feed-item').filter({ hasText: title })
	);
	await row.click();
	await expect(reader.getByTestId('viewer-entry-body')).toHaveText(body);

	return { family, title, body };
}

test('a viewer re-reads an opened entry offline', async ({ browser, page }) => {
	test.slow();

	const { family, body } = await aReaderMidStory(browser, page, 'ORd');
	const reader = family.viewer.page;
	try {
		await reader.context().setOffline(true);

		// Reload with no connection at all. The mirror served this once; it has to serve it
		// again, in full — a truncated or placeholder body would be worse than an honest error.
		await reader.reload();
		await expect(reader.getByTestId('viewer-entry-read')).toBeVisible();
		await expect(reader.getByTestId('viewer-entry-body')).toHaveText(body);
		await expect(reader.getByTestId('boot-error')).toHaveCount(0);
		await expect(reader.getByTestId('viewer-entry-error')).toHaveCount(0);
	} finally {
		await family.dispose();
	}
});

test("a viewer's offline question survives and lands", async ({ browser, page }) => {
	test.slow();

	const { family } = await aReaderMidStory(browser, page, 'OAsk');
	const reader = family.viewer.page;
	try {
		await reader.context().setOffline(true);

		// The composer takes it with no connection: `askQuestion` writes the mirror and the
		// outbox before any request, so the send is complete from the reader's point of view.
		const question = `Where were we going, ${uniqueName('ask')}?`;
		await reader.getByTestId('viewer-entry-ask').click();
		await reader.getByTestId('viewer-followup-text').fill(question);
		await reader.getByTestId('viewer-followup-submit').click();
		await expect(reader.getByTestId('viewer-followup-sent')).toHaveText(strings.viewer.askSent);
		// The words are gone from the box because they were *accepted*, not because they were
		// dropped — the list below is what proves the difference.
		await expect(reader.getByTestId('viewer-followup-text')).toHaveValue('');

		// And her own list already knows about it, still with no connection, listed as waiting.
		await reader.goto('/ask');
		const askRow = reader.getByTestId('ask-row').filter({ hasText: question });
		await expect(askRow).toBeVisible();
		await expect(askRow.getByTestId('ask-row-status')).toHaveText(strings.viewer.askWaiting);
		await expect(reader.getByTestId('ask-error')).toHaveCount(0);

		// Back on a connection, with no tap from anybody: it reaches the writer's pile, in the
		// asker's name. The attribution can only have come from the server — a question composed
		// offline carries no author name locally.
		await reader.context().setOffline(false);
		const pileRow = await reloadUntil(family.journaler.page, '/questions', (target) =>
			target.getByTestId('question-row').filter({ hasText: question })
		);
		await expect(pileRow.getByTestId('question-attribution')).toHaveText(
			strings.prompts.fromPerson(family.viewer.name)
		);
	} finally {
		await family.dispose();
	}
});

test('the bell degrades quietly offline', async ({ browser, page }) => {
	test.slow();

	const family = await aFamily(browser, page, 'OBel');
	const reader = family.viewer.page;
	try {
		await warmShell(reader, '/feed');

		// Dismissed rather than merely recorded, for the same reason the journaler spec above
		// dismisses: an unanswered dialog blocks the page and turns the failure being asserted
		// against into an unreadable timeout.
		const dialogs: string[] = [];
		reader.on('dialog', (dialog) => {
			dialogs.push(dialog.message());
			void dialog.dismiss();
		});

		await reader.context().setOffline(true);
		await reader.goto('/feed');

		// The bell is online-only and uncached by design, so with no signal it is a bell with no
		// badge — never a zero, which would be a claim, and never an error, which would be a
		// dialog about something nobody can act on (§13).
		await expect(reader.getByTestId('bell-open')).toBeVisible();
		await expect(reader.getByTestId('bell-count')).toHaveCount(0);

		await reader.getByTestId('bell-open').click();
		await expect(reader.getByTestId('bell-panel')).toBeVisible();
		await expect(reader.getByTestId('bell-empty')).toHaveText(strings.viewer.bellEmpty);

		await expect(reader.getByTestId('boot-error')).toHaveCount(0);
		await expect(reader.getByTestId('feed-error')).toHaveCount(0);
		expect(dialogs).toEqual([]);
	} finally {
		await family.dispose();
	}
});
