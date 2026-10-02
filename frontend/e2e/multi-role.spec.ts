import type { Page } from '@playwright/test';
import { expect, test } from './fixtures';
import { claimAsJournaler, signInAsNewJournaler } from './journaler';
import { createJournaler, createViewerLink, signInAsSteward, uniqueName } from './steward';

/**
 * A second Steward, created only for this file, who also writes a journal.
 *
 * `POST /api/auth/bootstrap` permits exactly one Steward ever — `shell-guard.spec.ts` and
 * `admin-guard.spec.ts` both sign in as the shared e2e Steward and assume they own no journal,
 * and every spec file runs `fullyParallel` against the one uvicorn server and one SQLite file
 * `global-setup.ts` sets up. Giving that shared Steward a journal here would make those specs'
 * assumptions false out from under them for the rest of the run. `POST /dev/steward-with-journal`
 * (gated by `EVERTOLD_DEV_SEED_API`, on for the whole e2e suite — see `playwright.config.ts`)
 * sidesteps that by creating an independent Steward the rest of the suite never touches; the
 * domain already tolerates more than one (`people/service.py::create_steward_with_journal`).
 */
async function makeStewardWithJournal(
	page: Page
): Promise<{ name: string; password: string; personId: string }> {
	const name = uniqueName('StewardWriter');
	const password = 'correct-horse-battery';
	const response = await page.request.post('/api/dev/steward-with-journal', {
		data: { display_name: name, password }
	});
	expect(response.ok(), 'the dev seed route must be enabled for the e2e webServer').toBe(true);
	const body = (await response.json()) as { person_id: string };
	return { name, password, personId: body.person_id };
}

/**
 * Signs in and waits for the post-login navigation to actually land — never just clicks and
 * returns. `login/+page.svelte`'s submit handler awaits its own `fetch` before navigating away
 * from `/login`, so a caller that moves on immediately (e.g. straight into `page.goto`) can
 * abort that in-flight request mid-navigation, which drops the session cookie the response was
 * about to set and strands the next `page.goto` on `/needs-link` (signed out) instead of
 * wherever the login actually should have landed.
 */
async function signInAs(page: Page, name: string, password: string): Promise<void> {
	await page.goto('/login');
	await page.getByTestId('login-name').fill(name);
	await page.getByTestId('login-password').fill(password);
	await page.getByTestId('login-submit').click();
	await page.waitForURL((url) => !url.pathname.startsWith('/login'));
}

test('a Steward who writes can reach the Journaler shell', async ({ page }) => {
	const { name, password } = await makeStewardWithJournal(page);
	await signInAs(page, name, password);

	await page.goto('/home');

	await expect(page).toHaveURL(/\/home$/);
	await expect(page.getByTestId('tab-write')).toBeVisible();
});

/**
 * Sets a radio and waits for the PATCH it fires to actually round-trip, not just for the DOM
 * to read "checked". `checked={person.default_surface === option.value}` is a one-way binding
 * (`admin/people/[id]/+page.svelte`'s `chooseSurface`) — Playwright's `.check()` forces the
 * native checkbox true on its own before Svelte re-renders anything, so `toBeChecked()` right
 * after it is true whether or not the PATCH has even reached the server yet. Signing out
 * before that PATCH resolves would sign back in against the *old* `default_surface`.
 */
async function chooseSurface(page: Page, personId: string, testId: string): Promise<void> {
	await Promise.all([
		page.waitForResponse(
			(response) =>
				response.url().endsWith(`/api/admin/people/${personId}/surface`) &&
				response.request().method() === 'PATCH'
		),
		page.getByTestId(testId).check()
	]);
}

test('the landing surface decides where they open', async ({ page }) => {
	const { name, password, personId } = await makeStewardWithJournal(page);
	await signInAs(page, name, password);

	await page.goto(`/admin/people/${personId}`);
	await chooseSurface(page, personId, 'surface-journal');

	await page.getByTestId('admin-sign-out').click();
	await signInAs(page, name, password);
	await expect(page).toHaveURL(/\/home$/);

	await page.goto(`/admin/people/${personId}`);
	await chooseSurface(page, personId, 'surface-admin');

	await page.getByTestId('admin-sign-out').click();
	await signInAs(page, name, password);
	await expect(page).toHaveURL(/\/admin$/);
});

// Re-asserted here, not just in shell-guard.spec.ts / admin-guard.spec.ts: this phase removed
// `!facts.is_steward` from both shell guards, and the surest way to know that change did not
// widen access for everybody else is to run the same non-Steward checks against the new guard.

test('a non-Steward still cannot reach /admin', async ({ browser, page }) => {
	const journaler = await signInAsNewJournaler(browser, page, 'MultiRoleG');
	try {
		await journaler.page.goto('/admin');

		await expect(journaler.page).toHaveURL(/\/home$/);
		await expect(journaler.page.getByTestId('admin-sign-out')).not.toBeVisible();
	} finally {
		await journaler.dispose();
	}
});

test('a Journaler with no grants still cannot reach /feed', async ({ browser, page }) => {
	const journaler = await signInAsNewJournaler(browser, page, 'MultiRoleF');
	try {
		await journaler.page.goto('/feed');

		await expect(journaler.page).toHaveURL(/\/home$/);
		await expect(journaler.page.getByTestId('tab-feed')).not.toBeVisible();
	} finally {
		await journaler.dispose();
	}
});

/**
 * A second bare Steward, created only for this file, with no journal.
 *
 * The `/journal`-less twin of `makeStewardWithJournal` above, via `/api/dev/steward`: giving
 * *this* file's own isolated Steward a journal through the admin UI is exactly what the two
 * tests below need to exercise, and doing that to the shared bootstrapped Steward would break
 * every other spec's "Sam owns no journal" assumption the same way `makeStewardWithJournal`'s
 * own comment already explains.
 */
async function makeBareSteward(page: Page): Promise<{ name: string; personId: string }> {
	const name = uniqueName('StewardBare');
	const response = await page.request.post('/api/dev/steward', {
		data: { display_name: name, password: 'correct-horse-battery' }
	});
	expect(response.ok(), 'the dev seed route must be enabled for the e2e webServer').toBe(true);
	const body = (await response.json()) as { person_id: string };
	return { name, personId: body.person_id };
}

test('a Steward gives themself a journal and claims it', async ({ page, browser }) => {
	const { name, personId } = await makeBareSteward(page);
	await signInAsSteward(page);

	await page.goto(`/admin/people/${personId}`);
	await page.getByTestId('person-give-journal').click();
	const claimUrl = await page.getByTestId('link-url').inputValue();
	expect(claimUrl).toContain('/join#');

	// A fresh context, exactly like the elder's phone: the greeting must read as a Journaler's
	// now that the claim link's own journal exists — the concrete fix this phase makes.
	const elder = await claimAsJournaler(browser, claimUrl, name);
	await elder.dispose();
});

test('the button disappears once they write one', async ({ page }) => {
	const { personId } = await makeBareSteward(page);
	await signInAsSteward(page);

	await page.goto(`/admin/people/${personId}`);
	await page.getByTestId('person-give-journal').click();
	await expect(page.getByTestId('link-url')).toBeVisible();

	await page.goto(`/admin/people/${personId}`);
	await expect(page.getByTestId('person-give-journal')).toHaveCount(0);
});

test('a Steward who writes is labelled as both', async ({ page }) => {
	const { name, personId } = await makeStewardWithJournal(page);
	await signInAsSteward(page);

	await page.goto('/admin');
	const row = page.getByTestId('admin-person-row').filter({ hasText: name });
	await expect(row).toContainText('Writes their own journal');
	await expect(row).toContainText('Looks after the family');

	await page.goto(`/admin/people/${personId}`);
	const relationships = page.getByTestId('person-relationships');
	await expect(relationships).toContainText('Writes their own journal');
	await expect(relationships).toContainText('Looks after the family');
});

test('their journal can be granted to somebody else', async ({ page }) => {
	const stewardWriter = await makeStewardWithJournal(page);
	await signInAsSteward(page);

	// A plain Journaler + Viewer, just to have a person to grant the Steward's journal to.
	const journalerName = uniqueName('MultiRoleJournaler');
	await page.goto('/admin');
	await createJournaler(page, journalerName);

	await page.goto('/admin');
	await createViewerLink(page, uniqueName('MultiRoleViewer'), journalerName);
	await expect(page).toHaveURL(/\/admin\/people\/.+$/);
	const viewerPageUrl = page.url();

	// The regression this phase closes: a Steward-who-writes' journal used to be invisible in
	// every other person's grant picker.
	await page.goto(viewerPageUrl);
	await page.getByTestId('grant-add').click();
	await page.getByTestId('grant-journal').selectOption({ label: stewardWriter.name });
	await page.getByTestId('grant-submit').click();

	await expect(page.getByTestId('grant-row').filter({ hasText: stewardWriter.name })).toBeVisible();
});

test('the Journaler shell links back to admin', async ({ page }) => {
	const { name, password, personId } = await makeStewardWithJournal(page);
	await signInAs(page, name, password);

	await page.goto(`/admin/people/${personId}`);
	await chooseSurface(page, personId, 'surface-journal');

	await page.getByTestId('admin-sign-out').click();
	await signInAs(page, name, password);
	await expect(page).toHaveURL(/\/home$/);

	// `login/+page.svelte` navigates here client-side and never repopulates the cached
	// `CachedAuth` in Dexie (only the boot layout's `identity()` does, on a full page load) —
	// the same "no live-query reactivity, force a fresh page.goto" pattern already documented
	// in `docs/plan-notes.md` for mirror-backed content. `isSteward` reads that cache, so a
	// reload is required before the link can appear.
	await page.reload();

	await page.getByTestId('shell-switch-admin').click();

	await expect(page).toHaveURL(/\/admin$/);
	await expect(page.getByTestId('admin-people')).toBeVisible();
});

test('the admin header keeps sign out beside the switcher, above the admin links', async ({
	page
}) => {
	// Fixed desktop width so "one row" is a fair claim on both projects: the regression was
	// a laptop-width header where the switcher's extra link pushed Sign out alone onto line 2.
	await page.setViewportSize({ width: 1024, height: 768 });
	const { name, password, personId } = await makeStewardWithJournal(page);
	await signInAs(page, name, password);

	// A full load, so the boot layout repopulates the `CachedAuth` the switcher reads.
	await page.goto(`/admin/people/${personId}`);
	const switcher = page.getByTestId('shell-switch-journal');
	const signOut = page.getByTestId('admin-sign-out');
	await expect(switcher).toBeVisible();

	const switchBox = await switcher.boundingBox();
	const signOutBox = await signOut.boundingBox();
	const navBox = await page.getByTestId('nav-install').boundingBox();
	if (switchBox === null || signOutBox === null || navBox === null) throw new Error('not laid out');

	expect(Math.abs(signOutBox.y - switchBox.y)).toBeLessThan(4);
	expect(navBox.y).toBeGreaterThanOrEqual(signOutBox.y + signOutBox.height);
});
