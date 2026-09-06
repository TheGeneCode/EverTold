import { expect, type Browser, type Page } from '@playwright/test';
import { newScaledContext } from './fixtures';
import { createJournaler, signInAsSteward, uniqueName } from './steward';
import { strings } from '../src/lib/strings';

export interface JournalerSession {
	page: Page;
	name: string;
	/** Close the context this helper opened. Always call it at the end of the test. */
	dispose: () => Promise<void>;
}

/**
 * Create a Journaler and sign in as them on a fresh context.
 *
 * A fresh context is essential: claiming sets a session cookie, and reusing the Steward's page
 * would leave two identities in one cookie jar — whichever the server saw last would win, and
 * the resulting failures look like product bugs rather than harness bugs. It is the same rule
 * `claim.spec.ts` follows, and the empty cookie jar *is* the test.
 *
 * Each call makes its own uniquely named Journaler, so specs stay parallel-safe. Each worker now
 * has its own backend and its own SQLite file (`e2e/instances.ts`), but the two Playwright
 * projects (desktop-chromium, mobile-iphone) still share a worker's instance across the run,
 * which is why names still have to stay unique.
 */
export async function signInAsNewJournaler(
	browser: Browser,
	stewardPage: Page,
	prefix = 'Jo'
): Promise<JournalerSession> {
	await signInAsSteward(stewardPage);
	const name = uniqueName(prefix);
	const claimUrl = await createJournaler(stewardPage, name);

	return claimAsJournaler(browser, claimUrl, name);
}

/**
 * Redeem an already-issued claim link on a fresh context.
 *
 * Split out of `signInAsNewJournaler` for the specs that have to do Steward work *between*
 * creating the person and claiming their link — the prompt-pile spec sets up a journal's
 * questions first, then watches the elder arrive to them.
 */
export async function claimAsJournaler(
	browser: Browser,
	claimUrl: string,
	name: string
): Promise<JournalerSession> {
	// `newScaledContext`, never `browser.newContext()`: this page is the one the audit specs
	// measure, and it is where the project's font scale has to land. See `fixtures.ts`.
	const context = await newScaledContext(browser);
	const page = await context.newPage();
	await claimJournalerOn(page, claimUrl, name);

	return { page, name, dispose: () => context.close() };
}

/**
 * Redeem a claim link on a page that is already open — the claim itself, with no cookie jar of
 * its own. `device-handover.spec.ts` needs exactly that; see `claimViewerOn` for why.
 *
 * `afterGreeting`, if given, runs once the greeting is visible and before the join action is
 * clicked — the only point at which the claim landing itself is on screen with a live token.
 * `onboarding-drill.spec.ts` uses it to `scan()` that screen; nothing else needs it, so it costs
 * every other caller nothing.
 */
export async function claimJournalerOn(
	page: Page,
	claimUrl: string,
	name: string,
	afterGreeting?: (page: Page) => Promise<void>
): Promise<void> {
	await page.goto(claimUrl);

	// The claim landing page greets them by name, then hands off to the journaler shell.
	await expect(page.getByTestId('join-greeting')).toHaveText(strings.join.journalerGreeting(name));
	if (afterGreeting) await afterGreeting(page);
	await page.getByTestId('join-action').click();
	await expect(page.getByTestId('tab-home')).toBeVisible();
}

/**
 * Warm the shell into the service-worker cache, as a real installed app already would have.
 *
 * Every offline spec needs this before `setOffline(true)`, or the first navigation with no
 * connection has no cached shell to fall back to and fails for a reason that has nothing to do
 * with what the test is about.
 *
 * `path` is the first screen to load, and it must be one this identity actually has: a Viewer
 * warming `/home` would be warming the Journaler's shell, which is not the one they will then
 * be asked to use offline.
 */
export async function warmShell(page: Page, path = '/home'): Promise<void> {
	await page.goto(path);
	await page.evaluate(() => navigator.serviceWorker.ready);
	// The first worker installs without claiming an already-loaded page, so control — and with
	// it the offline navigation fallback — only arrives on the next navigation.
	await page.reload();
	await expect
		.poll(() => page.evaluate(() => navigator.serviceWorker.controller !== null))
		.toBe(true);
}

/**
 * Type a body into the editor and wait for the chip to confirm it reached the server.
 *
 * "Safe ✓" and not "Saved": since the sync engine landed, an autosave only proves the text
 * is in the outbox. Waiting on the chip rather than a fixed timeout is what keeps these specs
 * honest about both the debounce (`createAutosave`, 1200ms) and the push, instead of racing
 * them.
 */
export async function writeBody(page: Page, body: string): Promise<void> {
	await page.getByTestId('entry-body').fill(body);
	await expect(page.getByTestId('save-status')).toHaveText(strings.editor.savedShared);
}

/**
 * The offline counterpart to `writeBody`: write a whole story with no network.
 *
 * Waits for "Saved on this device" rather than "Safe ✓" — offline that is the true and final
 * state of the write, and it is the chip the elder is meant to see. Waiting on it also proves
 * the op reached the durable outbox before the test cuts to the next step.
 *
 * `/write?new=1`, not `/write`: this helper always means "compose a brand-new offline entry".
 * Since `/write` now resumes the newest unfinished draft (mirror-only, so it works offline
 * too), a caller invoking this twice in one session without publishing in between — see
 * `offline.spec.ts`'s "two entries written offline" — would otherwise land back on the first
 * draft and overwrite it instead of creating a second one.
 */
export async function writeOffline(page: Page, body: string): Promise<void> {
	await page.goto('/write?new=1');
	await page.getByTestId('entry-body').fill(body);
	await expect(page.getByTestId('save-status')).toHaveText(strings.editor.savedLocally);
}

/** Open the single entry listed in My Journal. */
export async function openOnlyEntry(page: Page): Promise<void> {
	await expect(page.getByTestId('journal-entry')).toHaveCount(1);
	await page.getByRole('link', { name: strings.journal.open }).click();
	await expect(page.getByTestId('entry-read')).toBeVisible();
}
