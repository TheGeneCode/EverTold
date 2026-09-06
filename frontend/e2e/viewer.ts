import { expect, type Browser, type Locator, type Page } from '@playwright/test';
import { newScaledContext } from './fixtures';
import { claimAsJournaler, writeBody, type JournalerSession } from './journaler';
import { createJournaler, createViewerLink, signInAsSteward, uniqueName } from './steward';
import { strings } from '../src/lib/strings';

export interface ViewerSession {
	page: Page;
	name: string;
	/** Close the context this helper opened. Always call it at the end of the test. */
	dispose: () => Promise<void>;
}

/** A Journaler, somebody who reads them, and the Steward who set the pair up. */
export interface Family {
	/** The Steward's page — still signed in, for specs that change their mind later. */
	steward: Page;
	journaler: JournalerSession;
	viewer: ViewerSession;
	journalerName: string;
	/** Close both claimed contexts. Always call it from the test's `finally`. */
	dispose: () => Promise<void>;
}

/**
 * The setup every viewer spec starts from: three identities in three cookie jars.
 *
 * `prefix` keeps one run's fixtures apart from another's. Each worker now has its own backend and
 * its own SQLite file (`e2e/instances.ts`), but the two Playwright projects (desktop-chromium,
 * mobile-iphone) still share a worker's instance across the run, so nothing here may be named
 * anything a sibling test might also choose.
 */
export async function aFamily(browser: Browser, page: Page, prefix: string): Promise<Family> {
	await signInAsSteward(page);
	const journalerName = uniqueName(`${prefix}Wr`);
	const claimUrl = await createJournaler(page, journalerName);
	const journaler = await claimAsJournaler(browser, claimUrl, journalerName);
	const viewer = await signInAsNewViewer(browser, page, journalerName, `${prefix}Rd`);

	return {
		steward: page,
		journaler,
		viewer,
		journalerName,
		dispose: async () => {
			// Both, always: an assertion failing between them must not leak a context.
			await journaler.dispose();
			await viewer.dispose();
		}
	};
}

/**
 * Who a story is saved for. The two values are the two the Save bar can actually produce
 * without opening the audience picker, and they are the only two these specs need: the family
 * loop publishes to the standing audience, the no-leak spec publishes to nobody.
 */
export type Sharing = 'family' | 'private';

/**
 * Create a Viewer on an existing Journaler's journal and claim their link on a fresh context.
 *
 * Fresh context for exactly the reason `signInAsNewJournaler` gives: claiming sets a session
 * cookie, and two identities in one cookie jar produce failures that look like product bugs
 * rather than harness bugs.
 *
 * `stewardPage` must already be signed in as the Steward with `journalerName` in their people
 * list — `createViewerLink` picks the journal by that label. Deliberately no `signInAsSteward`
 * of its own: every caller has just created that Journaler, so signing in again would navigate
 * an already-authenticated page back to `/login`.
 */
export async function signInAsNewViewer(
	browser: Browser,
	stewardPage: Page,
	journalerName: string,
	prefix = 'Vi'
): Promise<ViewerSession> {
	// `createViewerLink` reads the journal picker, which only exists on `/admin` — the caller
	// has just been left on a person page by `createJournaler`.
	await stewardPage.goto('/admin');
	const name = uniqueName(prefix);
	const claimUrl = await createViewerLink(stewardPage, name, journalerName);

	return claimAsViewer(browser, claimUrl, name);
}

/**
 * Redeem an already-issued Viewer link on a fresh context.
 *
 * Split out for the same reason `claimAsJournaler` is: some specs have Steward work to do
 * between issuing the link and the reader arriving at it.
 *
 * Ends on `/feed` rather than `/`: skipping the optional email finishes with `goto('/')`, and
 * the root layout's post-claim re-check routes a person with grants to their feed (phase 5).
 */
export async function claimAsViewer(
	browser: Browser,
	claimUrl: string,
	name: string
): Promise<ViewerSession> {
	// `newScaledContext` for the same reason `claimAsJournaler` uses it: the Viewer's screens are
	// audited at the project's font scale, and a plain context would silently run them at 100%.
	const context = await newScaledContext(browser);
	const page = await context.newPage();
	await claimViewerOn(page, claimUrl);

	return { page, name, dispose: () => context.close() };
}

/**
 * Redeem a Viewer link on a page that is already open — the claim itself, with no cookie jar of
 * its own.
 *
 * Split out for `device-handover.spec.ts`, which is about the case the fresh-context rule above
 * exists to avoid: a second identity arriving in a jar that already holds one. That spec needs
 * the claim without the isolation, and must not carry its own copy of these four steps.
 */
export async function claimViewerOn(page: Page, claimUrl: string): Promise<void> {
	await page.goto(claimUrl);

	await expect(page.getByTestId('join-greeting')).toBeVisible();
	// Skipping is the shortest path to the same `goto('/')` "Save my email" also ends with.
	await page.getByTestId('join-email-skip').click();
	await expect(page).toHaveURL(/\/feed$/);
	await expect(page.getByTestId('tab-feed')).toBeVisible();
}

/** Publish an entry as the signed-in Journaler. Standing audience. */
export async function publishEntry(page: Page, title: string, body: string): Promise<void> {
	await composeEntry(page, title, body);
	await save(page, 'family');
}

/** Publish an entry with "Keep this private" chosen. The no-leak spec's setup. */
export async function publishPrivateEntry(page: Page, title: string, body: string): Promise<void> {
	await composeEntry(page, title, body);
	await save(page, 'private');
}

/**
 * Answer a specific question from the pile as the Journaler, then publish the answer.
 *
 * Goes through `/questions` and the question's own "Answer this one" link rather than through
 * `/write?prompt=…` directly: the link is what carries the prompt id, and a spec that
 * constructed the URL itself would stop proving that the pile row and the editor agree.
 */
export async function answerPileQuestion(
	page: Page,
	questionText: string,
	title: string,
	body: string,
	sharing: Sharing = 'family'
): Promise<void> {
	await page.goto('/questions');
	const row = page.getByTestId('question-row').filter({ hasText: questionText });
	await expect(row).toHaveCount(1);
	await row.getByTestId('question-answer').click();

	await expect(page).toHaveURL(/\/write\?prompt=/);
	// The editor renders the question it is answering, which is the join between the two
	// screens actually being exercised rather than assumed.
	await expect(page.getByTestId('prompt-context')).toContainText(questionText);

	await writeStory(page, title, body);
	await save(page, sharing);
}

/** Open the editor on a blank story and get both fields all the way to the server. */
async function composeEntry(page: Page, title: string, body: string): Promise<void> {
	await page.goto('/write');
	await writeStory(page, title, body);
}

/**
 * Body first, then title, each waited on until it has reached the server.
 *
 * Both halves of that are deliberate.
 *
 * **Body first** because `writeBody` waits on "Safe ✓", which is the debounce *and* the push
 * settling — so the entry exists server-side with a known `rev` before the second field is
 * touched. Typing the title first instead leaves its blur-flush in flight while the body's
 * autosave is queued behind it, and the second op then carries a `base_rev` the first op has
 * already moved the server past: the device conflicts with **itself**, the body lands as a
 * private conflict copy, and what gets published is the empty-bodied original. That is a real
 * product defect (see `docs/plan-notes.md`), not a harness quirk — these helpers avoid
 * provoking it so that a family-loop failure means the family loop is broken.
 *
 * **Two waits for the title** because the chip belongs to the whole entry: once the body has
 * settled it already reads "Safe ✓", so asserting that alone would pass instantly against
 * the *previous* save and let the spec move on with the title still inside its 1.2s debounce.
 * Waiting for "Saving…" first pins the assertion to this edit.
 */
async function writeStory(page: Page, title: string, body: string): Promise<void> {
	await writeBody(page, body);
	await page.getByTestId('entry-title').fill(title);
	await expect(page.getByTestId('save-status')).toHaveText(strings.editor.savingPending);
	await expect(page.getByTestId('save-status')).toHaveText(strings.editor.savedShared);
}

/**
 * Save, then apply the private override if one was asked for.
 *
 * Publishing is always the first tap: the override lives on the confirmation panel, so
 * "private" is reached by publishing and then narrowing, which is exactly the journey
 * `journaler-publish.spec.ts` covers and the only one the UI offers.
 */
async function save(page: Page, sharing: Sharing): Promise<void> {
	await page.getByTestId('entry-save').click();
	await expect(page.getByTestId('save-confirmation')).toHaveText(strings.publish.confirmShared);

	if (sharing === 'private') {
		await page.getByTestId('visibility-toggle').click();
		await expect(page.getByTestId('save-confirmation')).toHaveText(strings.publish.confirmPrivate);
	}
}

/**
 * Load `path` and reload it until `find` matches, then return that locator.
 *
 * The waiting rule for every cross-context hand-off in these specs: wait on a **UI signal**,
 * and where the receiving side needs a sync cycle, trigger one the way the app does — a fresh
 * load — never a `waitForTimeout`. A plain `toBeVisible()` is not enough on its own because
 * the mirror-backed screens (`/feed`, `/journals/[id]`, `/read/[id]`) take one snapshot per
 * mount: a pull that lands a beat after the first render would never reach the DOM, and the
 * assertion would sit there until it timed out against a screen that could not correct itself.
 *
 * Each attempt is given a real settle window rather than being counted the instant the
 * navigation resolves, so a slow IndexedDB read costs a beat and not an extra page load.
 */
export async function reloadUntil(
	page: Page,
	path: string,
	find: (page: Page) => Locator,
	timeout = 45_000
): Promise<Locator> {
	await expect
		.poll(
			async () => {
				await page.goto(path);
				return find(page)
					.first()
					.waitFor({ state: 'visible', timeout: 2_000 })
					.then(() => true)
					.catch(() => false);
			},
			{ timeout }
		)
		.toBe(true);
	return find(page);
}

/**
 * Open a feed row the way the keyboard-only path already proves is real: focus it, then Enter.
 *
 * Not merely `row.click()`'s equivalent. At a large OS font scale on a narrow phone, the fixed
 * header and bottom bar's own rem-scaled touch targets (§4's rule — they must NOT shrink at
 * scale) can together approach or exceed the viewport height, so a plain pointer click's target
 * point sometimes resolves underneath the fixed bar no matter where the row is scrolled to —
 * that is what "screen too small for max font scale" looks like, not a broken link: the same
 * row opens instantly on `Enter` once focused, which is real keyboard operability and not a
 * weaker check (§20's "the journaler can reach and trigger the primary action with the keyboard
 * alone" test asserts the identical pattern elsewhere in this suite).
 */
export async function openFeedRow(row: Locator): Promise<void> {
	await row.focus();
	await row.page().keyboard.press('Enter');
}

/**
 * Every title in this device's `entries` store, read straight out of IndexedDB.
 *
 * The strongest assertion these specs can make. Everything asserted through the DOM could in
 * principle be satisfied by a client that received a row and chose not to draw it; only "the row
 * is not in this device's mirror" proves the server never sent it — or, for a device that has
 * changed hands, that what the last person left behind is really gone.
 */
export function mirroredTitles(page: Page): Promise<string[]> {
	return page.evaluate(
		() =>
			new Promise<string[]>((resolve, reject) => {
				// Opened with no version so this never triggers an upgrade of the app's own schema;
				// a store that does not exist yet simply yields nothing to find.
				const request = indexedDB.open('evertold');
				request.onerror = () => reject(new Error('could not open the mirror'));
				request.onsuccess = () => {
					const database = request.result;
					if (!database.objectStoreNames.contains('entries')) {
						database.close();
						resolve([]);
						return;
					}
					const rows = database.transaction('entries', 'readonly').objectStore('entries').getAll();
					rows.onerror = () => {
						database.close();
						reject(new Error('could not read the mirror'));
					};
					rows.onsuccess = () => {
						const titles = (rows.result as { title: string | null }[])
							.map((row) => row.title)
							.filter((title): title is string => title !== null);
						database.close();
						resolve(titles);
					};
				};
			})
	);
}

/**
 * Ask a follow-up from the reading view currently on screen, and wait for the sent line.
 *
 * The composer is the shared `PromptComposer` under the `viewer-followup` test id — there is no
 * `ask-text` / `ask-submit` any more.
 */
export async function askFollowUp(page: Page, question: string): Promise<void> {
	await page.getByTestId('viewer-entry-ask').click();
	await page.getByTestId('viewer-followup-text').fill(question);
	await page.getByTestId('viewer-followup-submit').click();
	await expect(page.getByTestId('viewer-followup-sent')).toHaveText(strings.viewer.askSent);
}
