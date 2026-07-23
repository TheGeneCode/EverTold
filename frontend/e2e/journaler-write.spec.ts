import { expect, test } from '@playwright/test';
import { openOnlyEntry, signInAsNewJournaler, writeBody } from './journaler';
import { uniqueName } from './steward';
import { strings } from '../src/lib/strings';

/**
 * The two guarantees the editor exists to keep, proven in a real browser.
 *
 * UX-PRINCIPLES §11 forbids an unsaved-changes modal outright, which means the autosave engine
 * alone is responsible for getting the last keystroke to the server. Neither that nor the
 * survives-a-reload promise can be proven by a unit test: `createAutosave` has one
 * (`autosave.test.ts`), but the wiring between it, `beforeNavigate`, the lazy draft create and
 * the read view only exists inside `.svelte` files, which have no unit harness in this project.
 */

test('typing autosaves and survives a reload', async ({ browser, page }) => {
	const journaler = await signInAsNewJournaler(browser, page, 'Auto');
	try {
		const app = journaler.page;

		// Two paragraphs on purpose: the blank line between them is the part that regresses
		// silently, because only `white-space: pre-wrap` on the read view preserves it.
		const body = `The summer we drove to the coast, ${uniqueName('memory')}.\n\nNobody had a map.`;

		await app.getByTestId('home-write').click();
		await writeBody(app, body);

		await app.reload();
		await app.getByTestId('tab-journal').click();
		await openOnlyEntry(app);

		const read = app.getByTestId('entry-body-read');
		// textContent, not toHaveText: Playwright normalises whitespace for toHaveText, which
		// would happily pass on a body whose paragraph break had been collapsed away.
		expect(await read.textContent()).toBe(body);
		// And the break has to *render*, not merely survive the round-trip.
		await expect(read).toHaveCSS('white-space', 'pre-wrap');
	} finally {
		await journaler.dispose();
	}
});

test('navigating away mid-edit never prompts and never loses text', async ({ browser, page }) => {
	const journaler = await signInAsNewJournaler(browser, page, 'Nav');
	try {
		const app = journaler.page;

		// §11 is an absolute: no dialog of any kind may stand between a writer and a tab tap.
		const dialogs: string[] = [];
		app.on('dialog', (dialog) => dialogs.push(dialog.message()));

		const body = `Half a thought about ${uniqueName('leaving')}`;

		await app.getByTestId('home-write').click();
		await expect(app.getByTestId('entry-editor')).toBeVisible();

		// The flush is fire-and-forget by design — it cannot delay the navigation — so watch for
		// the write itself rather than reloading in a loop, which would abort the very request
		// under test and turn a real save into a phantom failure.
		//
		// The write reaches the server as a `/sync/push` now, not a PATCH: the editor enqueues a
		// durable op and the engine drains it. The engine never pushes an empty batch, so the
		// first push to appear is the one carrying this text.
		const saved = app.waitForResponse(
			(response) =>
				response.request().method() === 'POST' && response.url().includes('/api/sync/push')
		);

		await app.getByTestId('entry-body').fill(body);
		// Deliberately no wait: the 1200ms debounce has not fired, so only the `beforeNavigate`
		// flush can get this text to the server.
		await app.getByTestId('tab-journal').click();

		expect(dialogs).toEqual([]);
		expect((await saved).ok(), 'the beforeNavigate flush must reach the server').toBe(true);

		// My Journal fetched its list while that save was still in flight, so refresh once —
		// now that the write has landed, this cannot race it.
		await app.reload();
		await expect(app.getByTestId('journal-entry')).toHaveCount(1);
		await openOnlyEntry(app);
		await expect(app.getByTestId('entry-body-read')).toHaveText(body);
		expect(dialogs).toEqual([]);
	} finally {
		await journaler.dispose();
	}
});

test('an unpublished entry is badged as a draft in My Journal', async ({ browser, page }) => {
	const journaler = await signInAsNewJournaler(browser, page, 'Draft');
	try {
		const app = journaler.page;

		await app.getByTestId('home-write').click();
		await writeBody(app, `Not finished yet — ${uniqueName('draft')}`);

		await app.getByTestId('tab-journal').click();
		const card = app.getByTestId('journal-entry');
		await expect(card).toHaveCount(1);
		await expect(card.getByTestId('badge-draft')).toHaveText(strings.journal.badgeDraft);
	} finally {
		await journaler.dispose();
	}
});
