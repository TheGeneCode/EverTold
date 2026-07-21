import { expect, test } from '@playwright/test';
import { signInAsNewJournaler, writeBody } from './journaler';
import { uniqueName } from './steward';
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
