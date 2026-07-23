import { expect, test, type Page } from '@playwright/test';
import { signInAsNewJournaler, writeOffline } from './journaler';
import { uniqueName } from './steward';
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

/** Warm the shell into the service-worker cache, as a real installed app already would have. */
async function warmShell(page: Page): Promise<void> {
	await page.goto('/home');
	await page.evaluate(() => navigator.serviceWorker.ready);
	// The first worker installs without claiming an already-loaded page, so control — and with
	// it the offline navigation fallback — only arrives on the next navigation.
	await page.reload();
	await expect
		.poll(() => page.evaluate(() => navigator.serviceWorker.controller !== null))
		.toBe(true);
}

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
