import { expect, test } from './fixtures';
import { signInAsNewJournaler, writeBody } from './journaler';
import { tapWhile } from './midTap';
import { createViewerLink, uniqueName } from './steward';
import { strings } from '../src/lib/strings';

/**
 * Saving publishes, and the one visible override flips the entry between shared and private.
 *
 * Both assertions survive a reload on purpose: `SaveBar` and `VisibilityOverride` both hold
 * local state, so an assertion made without a reload would pass just as happily against a
 * change that never reached the server.
 */

test('saving publishes and the entry appears in My Journal', async ({ browser, page }) => {
	const journaler = await signInAsNewJournaler(browser, page, 'Pub');
	try {
		const app = journaler.page;

		await app.getByTestId('home-write').click();
		await writeBody(app, `A story worth sharing — ${uniqueName('published')}`);
		await app.getByTestId('entry-save').click();

		// §13: loud, warm, plain words — and it says what actually happened.
		await expect(app.getByTestId('save-confirmation')).toHaveText(strings.publish.confirmShared);

		await app.getByTestId('tab-journal').click();
		const card = app.getByTestId('journal-entry');
		await expect(card).toHaveCount(1);
		// A published entry on the standing audience is the ordinary case, and the ordinary case
		// carries no badge — badging it would make normal look like an exception.
		await expect(card.getByTestId('badge-draft')).toHaveCount(0);
		await expect(card.getByTestId('badge-private')).toHaveCount(0);
		await expect(card.getByTestId('badge-custom')).toHaveCount(0);
	} finally {
		await journaler.dispose();
	}
});

test('the override switches an entry to private', async ({ browser, page }) => {
	const journaler = await signInAsNewJournaler(browser, page, 'Priv');
	try {
		const app = journaler.page;

		await app.getByTestId('home-write').click();
		await writeBody(app, `Just for me — ${uniqueName('private')}`);
		await app.getByTestId('entry-save').click();
		await expect(app.getByTestId('save-confirmation')).toHaveText(strings.publish.confirmShared);

		const toggle = app.getByTestId('visibility-toggle');
		await expect(toggle).toHaveText(strings.publish.keepPrivate);
		await toggle.click();

		await expect(app.getByTestId('save-confirmation')).toHaveText(strings.publish.confirmPrivate);
		// The single control now offers the way back, which is what makes it reversible in one tap.
		await expect(toggle).toHaveText(strings.publish.makeShared);

		// Reload before asserting the badge: this is the step that proves the override committed
		// server-side rather than only updating what is on screen.
		await app.reload();
		await app.getByTestId('tab-journal').click();
		const card = app.getByTestId('journal-entry');
		await expect(card).toHaveCount(1);
		await expect(card.getByTestId('badge-private')).toHaveText(strings.journal.badgePrivate);
	} finally {
		await journaler.dispose();
	}
});

test('a save reaching the server mid-tap does not move the privacy button away', async ({
	browser,
	page
}) => {
	const journaler = await signInAsNewJournaler(browser, page, 'MidTap');
	try {
		const app = journaler.page;
		const status = app.getByTestId('save-status');

		await app.getByTestId('home-write').click();
		await writeBody(app, `Tapped as it landed — ${uniqueName('midtap')}`);

		// Hold the publish push so the moment it lands is ours to choose. On a slow phone this
		// window is seconds long.
		let release = (): void => {};
		const held = new Promise<void>((done) => (release = done));
		await app.route('**/api/sync/push', async (route) => {
			await held;
			await route.continue();
		});
		await app.getByTestId('entry-save').click();
		await expect(app.getByTestId('save-confirmation')).toHaveText(strings.publish.confirmShared);
		await expect(status).toHaveText(strings.editor.savedLocally);

		await tapWhile(app, app.getByTestId('visibility-toggle'), async () => {
			release();
			await expect(status).toHaveText(strings.editor.savedShared);
		});

		await expect(app.getByTestId('save-confirmation')).toHaveText(strings.publish.confirmPrivate);
	} finally {
		await journaler.dispose();
	}
});

test('the override is reachable before the first save, so an entry can start private', async ({
	browser,
	page
}) => {
	const journaler = await signInAsNewJournaler(browser, page, 'PrePriv');
	try {
		const app = journaler.page;

		await app.getByTestId('home-write').click();
		await writeBody(app, `Private from the first save — ${uniqueName('presave')}`);

		// The toggle must be live on the still-drafting entry, with no Save tap required to
		// reach it — otherwise the only route to privacy is publish-then-fix.
		const toggle = app.getByTestId('visibility-toggle');
		await expect(toggle).toHaveText(strings.publish.keepPrivate);
		await toggle.click();
		await expect(toggle).toHaveText(strings.publish.makeShared);

		// Saving now must confirm private, not shared — the entry is never published with the
		// default (shared) visibility even for a moment.
		await app.getByTestId('entry-save').click();
		await expect(app.getByTestId('save-confirmation')).toHaveText(strings.publish.confirmPrivate);

		await app.reload();
		await app.getByTestId('tab-journal').click();
		const card = app.getByTestId('journal-entry');
		await expect(card).toHaveCount(1);
		await expect(card.getByTestId('badge-private')).toHaveText(strings.journal.badgePrivate);
	} finally {
		await journaler.dispose();
	}
});

test('the custom-audience picker is usable before the first save', async ({ browser, page }) => {
	const journaler = await signInAsNewJournaler(browser, page, 'PreCustom');
	try {
		const app = journaler.page;
		// `createViewerLink` runs on the Steward's page and reads the journal picker, which only
		// exists on `/admin` -- `signInAsNewJournaler` leaves the Steward on this journaler's
		// own person page instead. A reader to pick is what makes the picker's list non-empty.
		await page.goto('/admin');
		const readerName = uniqueName('Reader');
		await createViewerLink(page, readerName, journaler.name);

		await app.getByTestId('home-write').click();
		await writeBody(app, `Picking before saving — ${uniqueName('custom')}`);

		// The full picker, one level deeper than the single toggle (§22), must be reachable
		// pre-save too -- not only the one-tap toggle.
		await app.getByTestId('visibility-choose').click();
		await expect(app.getByTestId('visibility-dialog')).toBeVisible();
		await app.getByTestId('visibility-option-custom').check();
		await app.getByTestId('visibility-person').check();
		await app.getByTestId('visibility-done').click();

		// Only now does the writer tap Save -- the final state must reflect the picked reader,
		// not the private fallback the empty-selection state briefly saved along the way.
		await app.getByTestId('entry-save').click();
		await expect(app.getByTestId('save-confirmation')).toHaveText(
			strings.publish.confirmCustom(strings.publish.chooseWhoCustom)
		);

		await app.reload();
		await app.getByTestId('tab-journal').click();
		const card = app.getByTestId('journal-entry');
		await expect(card).toHaveCount(1);
		await expect(card.getByTestId('badge-custom')).toHaveText(strings.journal.badgeCustom);
	} finally {
		await journaler.dispose();
	}
});

test('tapping Save immediately after the pre-save toggle still ends up private', async ({
	browser,
	page
}) => {
	const journaler = await signInAsNewJournaler(browser, page, 'RapidToggle');
	try {
		const app = journaler.page;

		await app.getByTestId('home-write').click();
		await writeBody(app, `Rapid toggle then save — ${uniqueName('rapid')}`);

		// Deliberately no wait between these two: `VisibilityOverride.apply()` is fired
		// fire-and-forget from the toggle handler, and nothing in SaveBar disables Save while
		// it is in flight. `sync/entries.ts`'s `serialized()` is what makes the
		// outbox ordering between `set_visibility` and `publish` actually guaranteed now, rather
		// than a race — this pins the outcome a real elder needs to be able to rely on: tap
		// toggle, tap Save, end up private, not shared.
		await app.getByTestId('visibility-toggle').click();
		await app.getByTestId('entry-save').click();

		await expect(app.getByTestId('save-confirmation')).toHaveText(strings.publish.confirmPrivate);

		await app.reload();
		await app.getByTestId('tab-journal').click();
		const card = app.getByTestId('journal-entry');
		await expect(card).toHaveCount(1);
		await expect(card.getByTestId('badge-private')).toHaveText(strings.journal.badgePrivate);
	} finally {
		await journaler.dispose();
	}
});
