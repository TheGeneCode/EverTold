import { expect, test } from '@playwright/test';
import { openOnlyEntry, signInAsNewJournaler, writeBody } from './journaler';
import { uniqueName } from './steward';
import { strings } from '../src/lib/strings';

/**
 * "Memories are sacred": no hard deletes in v1, so trashing must be fully reversible and the
 * text that comes back must be the text that went in. A restore that returns an altered body
 * is the failure this spec exists to catch — it would be silent everywhere else.
 */

test('trashing an entry hides it, and restoring brings it back unchanged', async ({
	browser,
	page
}) => {
	const journaler = await signInAsNewJournaler(browser, page, 'Trash');
	try {
		const app = journaler.page;
		const marker = uniqueName('kept');
		const body = `The kitchen table conversations, ${marker}.\n\nEvery Sunday.`;

		await app.getByTestId('home-write').click();
		await writeBody(app, body);
		await app.getByTestId('entry-save').click();
		await expect(app.getByTestId('save-confirmation')).toHaveText(strings.publish.confirmShared);

		await app.getByTestId('tab-journal').click();
		await openOnlyEntry(app);

		// No confirmation dialog before this (§12): the trash *is* the undo.
		await app.getByTestId('entry-trash').click();
		await expect(app.getByTestId('journal-entry')).toHaveCount(0);
		await expect(app.getByTestId('journal-empty')).toContainText(strings.journal.empty);

		// The trash is reachable only from Settings — the read view offers no second route to it.
		await app.getByTestId('settings-open').click();
		await app.getByTestId('settings-trash-link').click();

		await expect(app.getByRole('heading', { level: 1 })).toHaveText(strings.journal.trashTitle);
		const trashed = app.getByTestId('journal-entry');
		await expect(trashed).toHaveCount(1);
		await expect(trashed).toContainText(marker);

		await app.getByTestId('entry-restore').click();
		await expect(app.getByTestId('journal-announcement')).toHaveText(strings.journal.restored);
		await expect(app.getByTestId('journal-entry')).toHaveCount(0);

		await app.getByTestId('tab-journal').click();
		await openOnlyEntry(app);
		// Byte-identical, paragraph break and all. Anything less is a memory quietly altered.
		expect(await app.getByTestId('entry-body-read').textContent()).toBe(body);
	} finally {
		await journaler.dispose();
	}
});
