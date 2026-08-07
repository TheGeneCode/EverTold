import { expect, test } from '@playwright/test';
import { STEWARD_NAME, createJournaler, signInAsSteward, uniqueName } from './steward';
import { strings } from '../src/lib/strings';

// Serial within this file: the specs share one instance, and a half-finished sign-in racing
// a bootstrap produces failures that have nothing to do with the product.
test.describe.configure({ mode: 'serial' });

test('the setup screen is gone once the instance is set up', async ({ browser }) => {
	// The other half of the bootstrap story: it happens exactly once. A signed-out visitor
	// arriving after setup must never get a second chance to claim the instance — `/setup`
	// is deliberately absent from `session.ts`'s public-paths allowlist so the boot gate keeps
	// redirecting away from it even once it is no longer the *first* redirect's destination.
	// (Bootstrap itself runs in e2e/global-setup.ts; the backend's 409-forever rule is pinned
	// in backend/tests.) Phase 7 changed *where* that redirect lands — `/needs-link`, with
	// sign-in one tap away — but the setup wizard itself must still never render.
	const stranger = await browser.newContext();
	const page = await stranger.newPage();

	await page.goto('/setup');

	await expect(page).toHaveURL(/\/needs-link$/);
	await expect(page.getByTestId('needs-link')).toBeVisible();
	await expect(page.getByTestId('login-submit')).not.toBeVisible();

	await stranger.close();
});

test('a steward can create a journaler and hand over a working claim link', async ({
	page,
	browser
}) => {
	await signInAsSteward(page);

	const name = uniqueName('Grandma');
	const claimUrl = await createJournaler(page, name);
	expect(claimUrl).toContain('/join#');
	await expect(page.getByTestId('link-qr')).toBeVisible();

	// A FRESH context: an empty cookie jar, exactly like the elder's phone. Reusing this
	// context would let the Steward's own session mask a broken claim flow.
	const elder = await browser.newContext();
	const elderPage = await elder.newPage();
	await elderPage.goto(claimUrl);
	await expect(elderPage.getByTestId('join-greeting')).toContainText(name);

	// The token is gone from the URL, so a screenshot or a Back press cannot resurrect it.
	expect(elderPage.url()).not.toContain('#');

	// A second open of the same link is refused — kindly, and naming the Steward to ask.
	const stranger = await browser.newContext();
	const strangerPage = await stranger.newPage();
	await strangerPage.goto(claimUrl);
	await expect(strangerPage.getByTestId('join-unusable')).toBeVisible();
	// Named against the copy, not a bare 'Sam': the page also has a "Need help? Ask Sam."
	// footer, and matching either one would let the actual explanation go missing unnoticed.
	await expect(strangerPage.getByText(strings.join.unusableBody(STEWARD_NAME))).toBeVisible();

	await elder.close();
	await stranger.close();
});

test('an unusable link never says which kind of unusable it is', async ({ browser }) => {
	const stranger = await browser.newContext();
	const page = await stranger.newPage();

	await page.goto('/join#definitely-not-a-real-token');

	await expect(page.getByTestId('join-unusable')).toBeVisible();
	await expect(page.getByTestId('join-greeting')).toHaveCount(0);

	await stranger.close();
});

test('a claim link works on a fresh device even though the instance is already set up', async ({
	page,
	browser
}) => {
	// The boot gate must never redirect /join away — this is the rule that makes a texted
	// link work at all once the family is past first-run setup.
	await signInAsSteward(page);
	const claimUrl = await createJournaler(page, uniqueName('Pop'));

	const elder = await browser.newContext();
	const elderPage = await elder.newPage();
	await elderPage.goto(claimUrl);

	await expect(elderPage).toHaveURL(/\/join$/);
	await expect(elderPage.getByTestId('join-greeting')).toBeVisible();

	await elder.close();
});
