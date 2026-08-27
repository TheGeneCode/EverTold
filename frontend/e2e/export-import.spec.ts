import { expect, test } from '@playwright/test';
import { claimAsJournaler, openOnlyEntry, writeBody } from './journaler';
import { createJournaler, signInAsSteward, uniqueName } from './steward';
import { aFamily, publishEntry, reloadUntil } from './viewer';
import { strings } from '../src/lib/strings';

/**
 * The cross-context proof the whole phase exists for: a Steward can hand a family's memories
 * to another instance (or the same one, after something has gone wrong) and get them back.
 */

test('steward exports, deletes the entries, imports — the writer gets them back safely', async ({
	browser,
	page
}) => {
	// Two real browser downloads, a file upload, and a full import round trip, capped off by
	// `reloadUntil`'s own up-to-45s settle window — the same class of heavy, multi-step spec
	// that `admin-grants.spec.ts` and friends already budget for.
	test.slow();

	const family = await aFamily(browser, page, 'Rt');
	try {
		const title1 = uniqueName('First memory');
		const title2 = uniqueName('Second memory');
		await publishEntry(family.journaler.page, title1, 'The kitchen table, every Sunday.');
		await publishEntry(family.journaler.page, title2, 'The walk to school, every morning.');

		// Prove the Steward's own export screen actually works (the download mechanism), even
		// though its *content* is not what this test re-imports below. `visible_entry_filter`
		// has no Steward branch (deliberately — ARCHITECTURE.md keeps drafts and private
		// entries journaler-only, and export must not be the one read path that widens that),
		// so a Steward with no grant of their own on this journal exports zero entries; see
		// `test_scope_steward_without_grant_is_owner_but_sees_no_entries` and
		// `test_steward_exports_someone_elses_journal` in `backend/tests/`. There is no UI path
		// that gives a Steward a grant on someone else's journal, so this spec cannot exercise
		// "the Steward's own download contains the entries" — only that the button downloads.
		await family.steward.goto('/admin');
		const row = family.steward.locator('li').filter({ hasText: family.journalerName });
		await row.getByTestId('admin-person-export-link').click();
		await expect(family.steward.getByTestId('admin-export-heading')).toBeVisible();
		await Promise.all([
			family.steward.waitForEvent('download'),
			family.steward.getByTestId('admin-export-submit').click()
		]);

		// The archive that actually carries the entries: the writer's own download, which goes
		// through `visible_entry_filter`'s journaler branch and sees everything they wrote.
		await family.journaler.page.getByTestId('settings-open').click();
		await family.journaler.page.getByTestId('settings-export-link').click();
		const [download] = await Promise.all([
			family.journaler.page.waitForEvent('download'),
			family.journaler.page.getByTestId('export-submit').click()
		]);
		const archivePath = await download.path();
		if (archivePath === null) throw new Error('Download produced no local file.');

		// "Deletes the entries" — but only as far as a browser can reach. Trashing is the only
		// delete verb the API exposes (CLAUDE.md: no hard deletes in v1); it leaves the row
		// behind with a bumped `rev`, so re-importing this same-lineage archive classifies both
		// entries as `conflict` rather than `new`, and apply_plan keeps the trashed original in
		// place while adding the archive's version beside it as a private draft
		// (`create_conflict_copy` in `backend/src/evertold/journals/service.py`) — never a hard
		// restore into the Viewer's feed. A true fresh-instance wipe, where the row is genuinely
		// absent and the archive's copy comes back exactly as it was shared, is only reachable
		// by resetting the whole database — that property is what
		// `test_roundtrip_content_is_byte_identical` (`backend/tests/test_import_roundtrip.py`)
		// proves instead.
		await family.journaler.page.evaluate(async () => {
			const journalsRes = await fetch('/api/journals');
			const [journal] = (await journalsRes.json()) as { id: string }[];
			const entriesRes = await fetch(`/api/journals/${journal.id}/entries`);
			const { items: entries } = (await entriesRes.json()) as { items: { id: string }[] };
			await Promise.all(
				entries.map((entry) => fetch(`/api/entries/${entry.id}/trash`, { method: 'POST' }))
			);
		});

		await family.steward.goto('/admin/import');
		await family.steward.getByTestId('import-file').setInputFiles(archivePath);
		await expect(family.steward.getByTestId('import-summary')).toBeVisible();
		await expect(family.steward.getByTestId('import-summary')).toContainText('need your decision');

		await family.steward.getByTestId('import-submit').click();
		await expect(family.steward.getByTestId('import-result')).toBeVisible();
		await expect(family.steward.getByTestId('import-result-conflict-link')).toHaveCount(2);

		// Each import-created conflict copy is private/draft on purpose (create_conflict_copy)
		// and stays out of /journal until the writer decides - the same amber-banner flow
		// offline.spec.ts already exercises, just reached from import instead of a same-device
		// race. "Keep both" is the choice that discards nothing, the property this spec is
		// about. The banner only ever shows one pending pair at a time, so this resolves them
		// one at a time; reloadUntil (not a bare goto) waits out the pull that lands each
		// conflict copy in the mirror before its banner can appear.
		for (let i = 0; i < 2; i++) {
			const resolveLink = await reloadUntil(family.journaler.page, '/journal', (p) =>
				p.getByTestId('conflict-notice-action')
			);
			await resolveLink.click();
			await family.journaler.page.getByTestId('conflict-keep-both').click();
			await expect(family.journaler.page.getByTestId('conflict-done')).toHaveText(
				strings.conflicts.doneKeptBoth
			);
		}

		// Nothing was lost: the writer's own journal now holds both memories again, kept
		// safely beside whatever was trashed rather than overwriting it.
		// Each title gets its own `reloadUntil`, not one reload plus a bare assertion: the two
		// conflict copies can land in the mirror on different pull cycles, and `/journal` takes
		// one snapshot per mount (see `reloadUntil`'s own docstring) — a plain `toBeVisible()`
		// after the first reload would only pass if title2 happened to have already landed by
		// then, racing the second pull instead of waiting it out.
		await reloadUntil(family.journaler.page, '/journal', (p) => p.getByText(title1));
		await reloadUntil(family.journaler.page, '/journal', (p) => p.getByText(title2));
	} finally {
		await family.dispose();
	}
});

test('the journaler downloads their own journal from settings', async ({ browser, page }) => {
	await signInAsSteward(page);
	const journalerName = uniqueName('Dl');
	const claimUrl = await createJournaler(page, journalerName);
	const journaler = await claimAsJournaler(browser, claimUrl, journalerName);

	try {
		const app = journaler.page;
		await app.getByTestId('settings-open').click();
		await app.getByTestId('settings-export-link').click();
		await expect(app.getByTestId('export-submit')).toBeVisible();

		const [download] = await Promise.all([
			app.waitForEvent('download'),
			app.getByTestId('export-submit').click()
		]);

		expect(download.suggestedFilename()).toMatch(/^evertold-[a-z0-9-]+-\d{4}-\d{2}-\d{2}\.zip$/);
	} finally {
		await journaler.dispose();
	}
});

test('a memory prints as a keepsake', async ({ browser, page }) => {
	await signInAsSteward(page);
	const journalerName = uniqueName('Pr');
	const claimUrl = await createJournaler(page, journalerName);

	// A custom question with known text, asked by the Steward before the elder ever claims
	// their link — the deterministic way to get an entry with `answered_prompt_text` set,
	// which is what puts the `[data-print="question"]` marker on the page.
	await page.getByTestId('person-prompts-link').click();
	const questionText = uniqueName('What made you smile today');
	await page.getByTestId('admin-prompt-composer-text').fill(questionText);
	await page.getByTestId('admin-prompt-composer-submit').click();
	await expect(
		page.getByTestId('admin-prompt-row').filter({ hasText: questionText })
	).toBeVisible();

	const journaler = await claimAsJournaler(browser, claimUrl, journalerName);
	try {
		const app = journaler.page;
		// Home offers a custom question before anything from the library (same guarantee
		// `prompt-loop.spec.ts`'s "a Steward curates the pile" spec locks in), and answering it
		// there is a settled sync point — going straight to `/questions` right after claiming
		// races the mirror's first pull, which has not necessarily landed yet.
		await expect(app.getByTestId('todays-question-text')).toHaveText(questionText);
		await app.getByTestId('todays-question-answer').click();
		await expect(app).toHaveURL(/\/write\?prompt=/);
		await writeBody(app, 'The light through the kitchen window.');
		await app.getByTestId('entry-save').click();
		await expect(app.getByTestId('save-confirmation')).toHaveText(strings.publish.confirmShared);

		await app.getByTestId('tab-journal').click();
		await openOnlyEntry(app);

		const entry = app.locator('[data-print="entry"]');
		await expect(entry).toBeVisible();
		await expect(app.locator('[data-print="question"]')).toContainText(questionText);
		await expect(app.locator('[data-print="date"]')).toBeVisible();

		await app.emulateMedia({ media: 'print' });
		await expect(app.getByTestId('tab-home')).toBeHidden();
		const fontFamily = await entry.evaluate((el) => getComputedStyle(el).fontFamily);
		expect(fontFamily).toContain('Georgia');
	} finally {
		await journaler.dispose();
	}
});
