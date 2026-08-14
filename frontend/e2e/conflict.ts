import { expect, type Browser, type Page, type PlaywrightWorkerArgs } from '@playwright/test';
import { signInAsNewJournaler, warmShell, type JournalerSession } from './journaler';
import { strings } from '../src/lib/strings';

export interface ConflictedJournaler {
	journaler: JournalerSession;
	/** The entry that now exists in two versions, waiting to be resolved. */
	entryId: string;
	/** Close the context this helper opened. Always call it at the end of the test. */
	dispose: () => Promise<void>;
}

/**
 * A Journaler whose device is holding a real conflict: one entry, two bodies, and the notice
 * up on `/journal` waiting to be opened.
 *
 * Extracted from `offline.spec.ts` when `a11y.spec.ts` needed the same state to scan the
 * `/conflicts/[id]` screen. It is ~40 lines of exact sequencing where every wait is
 * load-bearing, and a second copy would be a second thing to get subtly wrong — a copy that
 * raced would scan a screen that had not loaded its versions yet and pass against nothing.
 *
 * The sequence, and why each step is what it is:
 *
 * 1. Write **online**, so the server has stamped a rev this device knows about.
 * 2. Go offline and edit. The op sits in the outbox carrying the pre-edit `base_rev`.
 * 3. Advance the server's rev behind the app's back, over a separate API context rather than
 *    the browser's — the browser context is offline, and this stands in for the second device
 *    a single-use claim link makes impossible to have.
 * 4. Reconnect. The queued push now carries a `base_rev` the server has moved past, which is
 *    precisely what the sync engine turns into a conflict copy rather than an overwrite.
 *
 * Chromium only, for the reason `offline.spec.ts` states at the top of the file:
 * `context.setOffline` plus service-worker registration is not reliable under WebKit. Callers
 * must skip themselves on other browsers — this helper cannot do it for them.
 */
export async function aConflictedJournaler(
	browser: Browser,
	stewardPage: Page,
	playwright: PlaywrightWorkerArgs['playwright'],
	prefix: string
): Promise<ConflictedJournaler> {
	const journaler = await signInAsNewJournaler(browser, stewardPage, prefix);
	const app = journaler.page;

	try {
		await warmShell(app);

		await app.goto('/write');
		await app.getByTestId('entry-body').fill('the original');
		await expect(app.getByTestId('save-status')).toHaveText(strings.editor.savedShared);

		await app.goto('/journal');
		await app.getByRole('link', { name: strings.journal.open }).first().click();
		await expect(app.getByTestId('entry-read')).toBeVisible();
		const entryId = new URL(app.url()).pathname.split('/').pop() as string;

		await app.context().setOffline(true);
		await app.goto(`/entries/${entryId}/edit`);
		await app.getByTestId('entry-body').fill('version A');
		await expect(app.getByTestId('save-status')).toHaveText(strings.editor.savedLocally);

		const api = await playwright.request.newContext({
			baseURL: new URL(app.url()).origin,
			storageState: await app.context().storageState()
		});
		const patched = await api.patch(`/api/entries/${entryId}`, { data: { body: 'version B' } });
		expect(patched.ok(), await patched.text()).toBe(true);
		await api.dispose();

		await app.context().setOffline(false);
		await app.goto('/journal');
		await expect(app.getByTestId('conflict-notice')).toBeVisible();

		return { journaler, entryId, dispose: journaler.dispose };
	} catch (error) {
		// The context is this helper's to own until it has handed it back; a failure partway
		// through must not leak one.
		await journaler.dispose();
		throw error;
	}
}
