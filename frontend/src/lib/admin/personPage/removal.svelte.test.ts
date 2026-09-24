import { fireEvent, render as mount, screen, waitFor } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import PersonPage from '../../../routes/admin/people/[id]/+page.svelte';
import { ApiError } from '$lib/api/client';
import {
	fetchRemovalImpact,
	listPeople,
	removePerson,
	restorePerson,
	type AdminPerson
} from '$lib/api/admin';
import { strings } from '$lib/strings';
import { deferred, impact, person, resetPersonPageMocks } from './helpers';

vi.mock('$app/state', () => import('./mocks').then((m) => m.appState()));
vi.mock('$app/navigation', () => import('./mocks').then((m) => m.appNavigation()));
vi.mock('$app/paths', () => import('./mocks').then((m) => m.appPaths()));
vi.mock('$lib/admin/issued.svelte', () => import('./mocks').then((m) => m.issued()));
vi.mock('$lib/api/admin', () => import('./mocks').then((m) => m.adminApi()));
vi.mock('$lib/api/adminEmail', () => import('./mocks').then((m) => m.adminEmailApi()));

beforeEach(resetPersonPageMocks);

/**
 * The remove/restore section (`routes/admin/people/[id]/+page.svelte`, lines ~654-end) — the
 * "loud warning" screen the user explicitly asked for, and the one file in phase 4 not entirely
 * written by the primary session model. It had zero Vitest coverage before this pass: every
 * assertion below is new. The e2e specs (`e2e/remove-people.spec.ts`) already prove the button
 * reaches the server end to end for a viewer and for a journaler with one entry; this suite
 * covers the boundary cells e2e doesn't reach cheaply — the blocked branches, the zero-entry
 * warn-but-no-export-link branch the phase 4 handoff named as its one known gap, DOM ordering,
 * re-entry guards, and failure paths for both remove and restore.
 */
describe('taking somebody out of the family', () => {
	it('renders no "take out of the family" section at all when the block is self (issue #17)', async () => {
		vi.mocked(fetchRemovalImpact).mockResolvedValue(impact({ blocked: 'self' }));

		mount(PersonPage);

		// The heading renders until the impact fetch resolves and `hideRemovalSection` flips.
		await waitFor(() =>
			expect(screen.queryByText(strings.admin.removeHeading)).not.toBeInTheDocument()
		);
		expect(screen.queryByTestId('person-remove-blocked')).not.toBeInTheDocument();
		expect(screen.queryByTestId('person-remove-disclose')).not.toBeInTheDocument();
		expect(screen.queryByTestId('person-remove')).not.toBeInTheDocument();
	});

	it('shows the last-steward-blocked reason', async () => {
		vi.mocked(fetchRemovalImpact).mockResolvedValue(impact({ blocked: 'last_steward' }));

		mount(PersonPage);

		expect(await screen.findByTestId('person-remove-blocked')).toHaveTextContent(
			strings.admin.removeBlockedLastSteward
		);
		expect(screen.queryByTestId('person-remove')).not.toBeInTheDocument();
	});

	it('shows the disclosure with no warnings block for a viewer-only person with nothing to warn about', async () => {
		vi.mocked(fetchRemovalImpact).mockResolvedValue(impact());

		mount(PersonPage);
		await fireEvent.click(await screen.findByTestId('person-remove-disclose'));

		expect(screen.queryByTestId('person-remove-warnings')).not.toBeInTheDocument();
		expect(screen.queryByTestId('person-remove-export')).not.toBeInTheDocument();
		expect(screen.getByTestId('person-remove')).toBeInTheDocument();
	});

	it('renders warnings, then the export link, then the button — in that DOM order — for a journaler with memories and readers', async () => {
		vi.mocked(fetchRemovalImpact).mockResolvedValue(
			impact({
				writes_journal_id: 'journal-1',
				writes_journal_title: "Grandma's journal",
				entry_count: 3,
				reader_count: 2
			})
		);

		mount(PersonPage);
		await fireEvent.click(await screen.findByTestId('person-remove-disclose'));

		const warnings = screen.getByTestId('person-remove-warnings');
		const exportLink = screen.getByTestId('person-remove-export');
		const removeButton = screen.getByTestId('person-remove');

		expect(warnings).toHaveTextContent("Grandma's journal");
		// `$app/paths`'s `resolve` is mocked to ignore route params in this file (see the
		// prompts-link test in `relationships.svelte.test.ts`), so the id substitution itself is an e2e concern — this only
		// pins that the link renders at all, gated correctly on entry_count.
		expect(exportLink).toHaveAttribute('href', '/admin/journals/[id]/export');
		// §7 requires the consequences to be readable before the tap: warnings, then the
		// "save a copy first" link, then the button — never the other way round.
		expect(
			warnings.compareDocumentPosition(exportLink) & Node.DOCUMENT_POSITION_FOLLOWING
		).toBeTruthy();
		expect(
			exportLink.compareDocumentPosition(removeButton) & Node.DOCUMENT_POSITION_FOLLOWING
		).toBeTruthy();
	});

	it('warns about an empty journal but offers no export link — the zero-entry branch the phase 4 handoff flagged as e2e-uncovered', async () => {
		vi.mocked(fetchRemovalImpact).mockResolvedValue(
			impact({
				writes_journal_id: 'journal-1',
				writes_journal_title: "Grandma's journal",
				entry_count: 0
			})
		);

		mount(PersonPage);
		await fireEvent.click(await screen.findByTestId('person-remove-disclose'));

		expect(screen.getByTestId('person-remove-warnings')).toHaveTextContent(
			strings.admin.removeWritesNoEntries('Grandma')
		);
		expect(screen.queryByTestId('person-remove-export')).not.toBeInTheDocument();
		expect(screen.getByTestId('person-remove')).toBeInTheDocument();
	});

	it('removes the person, re-fetches with listPeople(true), and shows the banner and restore control', async () => {
		vi.mocked(fetchRemovalImpact).mockResolvedValue(impact());
		vi.mocked(listPeople)
			.mockResolvedValueOnce([person()])
			.mockResolvedValueOnce([person({ removed_at: '2026-08-20T00:00:00Z' })]);
		vi.mocked(removePerson).mockResolvedValue(person({ removed_at: '2026-08-20T00:00:00Z' }));

		mount(PersonPage);
		await fireEvent.click(await screen.findByTestId('person-remove-disclose'));
		await fireEvent.click(screen.getByTestId('person-remove'));

		expect(removePerson).toHaveBeenCalledWith('person-1');
		expect(await screen.findByTestId('person-removed-banner')).toHaveTextContent('Grandma');
		expect(await screen.findByTestId('person-restore')).toBeInTheDocument();
		expect(listPeople).toHaveBeenCalledTimes(2);
	});

	it('ignores a second click on remove while the first is still in flight', async () => {
		vi.mocked(fetchRemovalImpact).mockResolvedValue(impact());
		const pending = deferred<AdminPerson>();
		vi.mocked(removePerson).mockReturnValue(pending.promise);

		mount(PersonPage);
		await fireEvent.click(await screen.findByTestId('person-remove-disclose'));
		const removeButton = screen.getByTestId('person-remove');

		const first = fireEvent.click(removeButton);
		const second = fireEvent.click(removeButton);
		await Promise.all([first, second]);
		pending.resolve(person({ removed_at: '2026-08-20T00:00:00Z' }));
		await pending.promise;

		expect(removePerson).toHaveBeenCalledTimes(1);
	});

	it('shows the error and re-enables the button when removal fails, leaving the person not removed', async () => {
		vi.mocked(fetchRemovalImpact).mockResolvedValue(impact());
		vi.mocked(removePerson).mockRejectedValue(new ApiError(409, 'Cannot remove.'));

		mount(PersonPage);
		await fireEvent.click(await screen.findByTestId('person-remove-disclose'));
		const removeButton = screen.getByTestId<HTMLButtonElement>('person-remove');

		await fireEvent.click(removeButton);

		expect(await screen.findByTestId('admin-error')).toHaveTextContent('Cannot remove.');
		expect(removeButton.disabled).toBe(false);
		expect(screen.queryByTestId('person-removed-banner')).not.toBeInTheDocument();
	});

	it('a network-style (non-ApiError) removal failure also resets removingPerson and shows the generic error', async () => {
		vi.mocked(fetchRemovalImpact).mockResolvedValue(impact());
		vi.mocked(removePerson).mockRejectedValue(new TypeError('Failed to fetch'));

		mount(PersonPage);
		await fireEvent.click(await screen.findByTestId('person-remove-disclose'));
		const removeButton = screen.getByTestId<HTMLButtonElement>('person-remove');

		await fireEvent.click(removeButton);

		expect(await screen.findByTestId('admin-error')).toHaveTextContent(strings.errors.generic);
		expect(removeButton.disabled).toBe(false);
	});

	it('documents that the restore-section heading reuses the plural "People you took out" copy on a single-person screen', async () => {
		// Not a logic bug — `strings.admin.removedHeading` is authored for the list disclosure on
		// `routes/admin/+page.svelte` ("People you took out"), and this h2 reuses the same string
		// above a single Restore button for one named person. Pinned rather than fixed: a content
		// call, not a behavioural one, but worth a second pair of eyes given this is the section
		// the user asked to be unambiguous.
		vi.mocked(fetchRemovalImpact).mockResolvedValue(impact());
		vi.mocked(listPeople).mockResolvedValue([person({ removed_at: '2026-08-15T00:00:00Z' })]);

		mount(PersonPage);

		expect(
			await screen.findByRole('heading', { level: 2, name: strings.admin.removedHeading })
		).toBeInTheDocument();
	});
});

describe('putting them back', () => {
	it('restores the person, re-fetches, and hides the removed banner', async () => {
		vi.mocked(fetchRemovalImpact).mockResolvedValue(impact());
		vi.mocked(listPeople)
			.mockResolvedValueOnce([person({ removed_at: '2026-08-15T00:00:00Z' })])
			.mockResolvedValueOnce([person({ removed_at: null })]);
		vi.mocked(restorePerson).mockResolvedValue(person({ removed_at: null }));

		mount(PersonPage);
		const restoreButton = await screen.findByTestId('person-restore');
		expect(screen.getByTestId('person-removed-banner')).toBeInTheDocument();

		await fireEvent.click(restoreButton);

		expect(restorePerson).toHaveBeenCalledWith('person-1');
		await expect.poll(() => screen.queryByTestId('person-removed-banner')).toBeNull();
		expect(await screen.findByTestId('person-remove-disclose')).toBeInTheDocument();
	});

	it('ignores a second click on restore while the first is still in flight', async () => {
		vi.mocked(fetchRemovalImpact).mockResolvedValue(impact());
		vi.mocked(listPeople).mockResolvedValue([person({ removed_at: '2026-08-15T00:00:00Z' })]);
		const pending = deferred<AdminPerson>();
		vi.mocked(restorePerson).mockReturnValue(pending.promise);

		mount(PersonPage);
		const restoreButton = await screen.findByTestId('person-restore');

		const first = fireEvent.click(restoreButton);
		const second = fireEvent.click(restoreButton);
		await Promise.all([first, second]);
		pending.resolve(person({ removed_at: null }));
		await pending.promise;

		expect(restorePerson).toHaveBeenCalledTimes(1);
	});

	it('shows the error and re-enables restore when it fails, leaving the person still removed', async () => {
		vi.mocked(fetchRemovalImpact).mockResolvedValue(impact());
		vi.mocked(listPeople).mockResolvedValue([person({ removed_at: '2026-08-15T00:00:00Z' })]);
		vi.mocked(restorePerson).mockRejectedValue(new ApiError(500, 'Something went wrong.'));

		mount(PersonPage);
		const restoreButton = await screen.findByTestId<HTMLButtonElement>('person-restore');

		await fireEvent.click(restoreButton);

		expect(await screen.findByTestId('admin-error')).toHaveTextContent('Something went wrong.');
		expect(restoreButton.disabled).toBe(false);
		expect(screen.getByTestId('person-removed-banner')).toBeInTheDocument();
	});
});
