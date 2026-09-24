import type { Page } from '@playwright/test';
import { expect, test } from './fixtures';
import { createJournaler, signInAsSteward, uniqueName } from './steward';
import { strings } from '../src/lib/strings';

/**
 * The Groups screen (`/admin/audiences`) has a full Vitest backstop for its pure display
 * logic (`src/lib/admin/audiences.test.ts`), but `.svelte` components have no unit harness in
 * this project — the component itself (create, rename, autosave-on-toggle, the default
 * radios, the missing-default warning) was previously only exercised by hand. These specs
 * close that gap.
 *
 * Each test creates its own Journaler via `uniqueName`, so tests can run unserialized even
 * though every project shares one uvicorn server and one SQLite file.
 */

function journalSection(page: Page, journalerName: string) {
	return page.locator('section').filter({
		has: page.getByRole('heading', { level: 2, name: `${journalerName}'s journal`, exact: true })
	});
}

test('creating and renaming a group persists across a reload', async ({ page }) => {
	await signInAsSteward(page);
	const journalerName = uniqueName('Ren');
	await createJournaler(page, journalerName);

	await page.goto('/admin/audiences');
	const section = journalSection(page, journalerName);

	// A freshly created journal already carries its auto-created "Family" default audience —
	// this must not be confused with a missing-default state.
	await expect(section.getByTestId('audience-default-warning')).not.toBeVisible();
	await expect(section.getByTestId('audience-group')).toHaveCount(1);

	// "Zzz" so this group always sorts after "Family" (service orders by name) and `.last()`
	// below is unambiguous.
	const groupName = `Zzz ${uniqueName('group')}`;
	await section.getByTestId('audience-create-name').fill(groupName);
	await section.getByTestId('audience-create-submit').click();

	await expect(section.getByTestId('audience-group')).toHaveCount(2);
	const newGroup = section.getByTestId('audience-group').last();
	await expect(newGroup.getByTestId('audience-name')).toHaveValue(groupName);

	const renamedName = `${groupName}-renamed`;
	await newGroup.getByTestId('audience-name').fill(renamedName);
	await newGroup.getByTestId('audience-save').click();
	await expect(newGroup.getByText(strings.audiences.saved)).toBeVisible();

	// Reload: the rename must have actually committed, not just updated local state.
	await page.reload();
	const reloadedGroup = journalSection(page, journalerName).getByTestId('audience-group').last();
	await expect(reloadedGroup.getByTestId('audience-name')).toHaveValue(renamedName);
});

test('toggling membership on a group autosaves and persists', async ({ page }) => {
	await signInAsSteward(page);
	const journalerName = uniqueName('Mem');
	await createJournaler(page, journalerName);

	// A viewer with a grant on this journal, so eligibleMembers is non-empty. The admin "add
	// viewer" flow auto-adds them to the journal's standing default ("Family"), so a second
	// group is needed to exercise an actual unchecked -> checked toggle.
	//
	// Revisiting /admin here (rather than staying on the person page the create flow lands
	// on) is deliberate: this is the first spec to reload the people list right after
	// creating someone, which is the ordinary state of having an active, unclaimed link. It
	// once crashed the whole page silently (`personLinkSummary` / people/links.test.ts).
	const viewerName = uniqueName('Viewer');
	await page.goto('/admin');
	await page.getByTestId('admin-add-viewer').click();
	await page.getByTestId('admin-viewer-name').fill(viewerName);
	await page.getByTestId('admin-viewer-journal').selectOption({ label: journalerName });
	await page.getByTestId('admin-viewer-submit').click();
	await expect(page.getByTestId('person-name')).toContainText(viewerName);

	await page.goto('/admin/audiences');
	const section = journalSection(page, journalerName);

	const groupName = `Zzz ${uniqueName('group')}`;
	await section.getByTestId('audience-create-name').fill(groupName);
	await section.getByTestId('audience-create-submit').click();
	const newGroup = section.getByTestId('audience-group').last();
	await expect(newGroup.getByTestId('audience-name')).toHaveValue(groupName);

	const checkbox = newGroup.getByLabel(viewerName);
	await expect(checkbox).not.toBeChecked();
	await expect(newGroup.getByText(strings.audiences.noMembers)).toBeVisible();

	await checkbox.check();
	await expect(newGroup.getByText(strings.audiences.memberJust(viewerName))).toBeVisible();
	await expect(page.getByTestId('audience-error')).toHaveCount(0);

	// Reload: membership autosaved on toggle, so it must survive a fresh fetch.
	await page.reload();
	const reloadedGroup = journalSection(page, journalerName).getByTestId('audience-group').last();
	await expect(reloadedGroup.getByLabel(viewerName)).toBeChecked();
});

test('clearing the standing default shows the warning; choosing one hides it again', async ({
	page
}) => {
	await signInAsSteward(page);
	const journalerName = uniqueName('Def');
	await createJournaler(page, journalerName);

	await page.goto('/admin/audiences');
	const section = journalSection(page, journalerName);

	// Baseline: the auto-created "Family" audience is already the default.
	await expect(section.getByTestId('audience-default-warning')).not.toBeVisible();
	const familyRadio = section.getByRole('radio', { name: 'Family', exact: true });
	await expect(familyRadio).toBeChecked();

	const noneRadio = section.getByRole('radio', {
		name: strings.audiences.defaultNone,
		exact: true
	});
	await noneRadio.check();
	await expect(section.getByTestId('audience-default-warning')).toBeVisible();
	await expect(section.getByTestId('audience-default-warning')).toHaveText(
		strings.audiences.defaultMissingWarning
	);

	// Re-clearing an already-null default must stay a no-op, not an error.
	await noneRadio.check();
	await expect(section.getByTestId('audience-default-warning')).toBeVisible();
	await expect(page.getByTestId('audience-error')).toHaveCount(0);

	await familyRadio.check();
	await expect(section.getByTestId('audience-default-warning')).not.toBeVisible();

	// Reload: both the clear and the re-set actually committed server-side.
	await page.reload();
	const reloaded = journalSection(page, journalerName);
	await expect(reloaded.getByTestId('audience-default-warning')).not.toBeVisible();
	await expect(reloaded.getByRole('radio', { name: 'Family', exact: true })).toBeChecked();
});

test('deleting a non-default group requires a second tap, then removes it', async ({ page }) => {
	await signInAsSteward(page);
	const journalerName = uniqueName('Del');
	await createJournaler(page, journalerName);

	await page.goto('/admin/audiences');
	const section = journalSection(page, journalerName);

	const groupName = `Zzz ${uniqueName('group')}`;
	await section.getByTestId('audience-create-name').fill(groupName);
	await section.getByTestId('audience-create-submit').click();
	await expect(section.getByTestId('audience-group')).toHaveCount(2);
	const newGroup = section.getByTestId('audience-group').last();

	// First tap only arms the confirm — the group must not vanish yet, and the count in the
	// confirm copy reflects that nothing is shared with this brand-new group.
	await newGroup.getByTestId('audience-delete').click();
	await expect(newGroup.getByTestId('audience-delete-confirm')).toHaveText(
		strings.audiences.deleteConfirm(groupName, 0)
	);
	await expect(section.getByTestId('audience-group')).toHaveCount(2);

	await newGroup.getByTestId('audience-delete-yes').click();
	await expect(section.getByTestId('audience-group')).toHaveCount(1);
	await expect(page.getByTestId('audience-error')).toHaveCount(0);

	// Reload: the delete actually committed server-side, not just local state.
	await page.reload();
	await expect(journalSection(page, journalerName).getByTestId('audience-group')).toHaveCount(1);
});

test('deleting the standing default group is refused and keeps the confirm step open', async ({
	page
}) => {
	await signInAsSteward(page);
	const journalerName = uniqueName('DelDef');
	await createJournaler(page, journalerName);

	await page.goto('/admin/audiences');
	const section = journalSection(page, journalerName);
	// The auto-created "Family" audience is already the journal's default (per the baseline
	// asserted in the test above), so deleting it must hit the 409 guard.
	const familyGroup = section.getByTestId('audience-group').first();

	await familyGroup.getByTestId('audience-delete').click();
	await familyGroup.getByTestId('audience-delete-yes').click();

	await expect(page.getByTestId('audience-error')).toHaveText(
		'This group is the standing default — choose a different one first.'
	);
	// The confirm step must stay armed after a failed delete, not silently reset — otherwise a
	// Steward who reads the error has to re-arm the confirm from scratch to retry or reconsider.
	await expect(familyGroup.getByTestId('audience-delete-confirm')).toBeVisible();
	await expect(section.getByTestId('audience-group')).toHaveCount(1);
});
