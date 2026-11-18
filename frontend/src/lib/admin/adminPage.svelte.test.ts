import { fireEvent, render as mount, screen } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import AdminPage from '../../routes/admin/+page.svelte';
import { listAudiences, listPeople } from '#lib/api/admin.ts';
import type { AdminPerson, PersonJournal } from '#lib/api/admin.ts';
import { strings } from '#lib/strings.ts';

/**
 * `routes/admin/+page.svelte` had no Vitest coverage at all before this pass — only the pure
 * helpers it composes (`livePeople`/`removedPeople` in `removal.test.ts`, `sortPeople`/
 * `writtenJournalId` in `people/`) were tested, and one e2e spec
 * (`e2e/remove-people.spec.ts`) covers a single-removed-person happy path end to end. This file
 * covers the phase 4 handoff's risk areas #3 and #4: the new-Viewer journal picker excluding a
 * removed Journaler, and the "People you took out" disclosure with more than one removed person.
 */

vi.mock('$app/navigation', () => ({ goto: vi.fn() }));
vi.mock('$app/paths', () => import('#lib/testing/appPaths.ts').then((m) => m.appPaths()));
vi.mock('#lib/admin/issued.svelte.ts', () => ({ holdIssued: vi.fn() }));
vi.mock('#lib/api/admin.ts', () => ({
	listPeople: vi.fn(),
	listAudiences: vi.fn(),
	createJournaler: vi.fn(),
	createViewer: vi.fn()
}));

function journal(overrides: Partial<PersonJournal> = {}): PersonJournal {
	return {
		journal_id: 'journal-1',
		journal_title: "Grandma's journal",
		journaler_display_name: 'Grandma',
		relation: 'writes',
		retired: false,
		...overrides
	};
}

function person(overrides: Partial<AdminPerson> = {}): AdminPerson {
	const role = overrides.role ?? 'journaler';
	const journalId = overrides.journal_id === undefined ? 'journal-1' : overrides.journal_id;
	const displayName = overrides.display_name ?? 'Grandma';
	const journals: PersonJournal[] =
		overrides.journals ??
		(role === 'journaler' && journalId
			? [journal({ journal_id: journalId, journaler_display_name: displayName })]
			: []);
	return {
		id: 'p-1',
		display_name: displayName,
		is_steward: false,
		email: null,
		roles: [role],
		role,
		journal_id: journalId,
		device_count: 0,
		latest_link_state: null,
		nudge: true,
		digest: true,
		answered: true,
		asked: true,
		journals,
		default_surface: null,
		removed_at: null,
		...overrides
	};
}

beforeEach(() => {
	vi.clearAllMocks();
	vi.mocked(listAudiences).mockResolvedValue([]);
});

describe('the main people list and the removed split', () => {
	it('shows the loading line before the first fetch resolves', () => {
		vi.mocked(listPeople).mockReturnValue(new Promise(() => {}));

		mount(AdminPage);

		expect(screen.getByText(strings.admin.loading)).toBeInTheDocument();
	});

	it('fetches with includeRemoved=true so a removed person can still be found under the disclosure', async () => {
		vi.mocked(listPeople).mockResolvedValue([person()]);

		mount(AdminPage);

		await screen.findByTestId('admin-people');
		expect(listPeople).toHaveBeenCalledWith(true);
	});

	it('shows the empty-list message when every person is removed, even though the removed disclosure has entries', async () => {
		vi.mocked(listPeople).mockResolvedValue([
			person({ id: 'r-1', display_name: 'Ruth', removed_at: '2026-08-15T00:00:00Z' })
		]);

		mount(AdminPage);

		expect(await screen.findByText(strings.admin.noPeople)).toBeInTheDocument();
		expect(screen.queryByTestId('admin-person-row')).not.toBeInTheDocument();
		expect(screen.getByTestId('admin-removed-people')).toBeInTheDocument();
	});

	it('excludes a removed person from the main list row but keeps a live person visible', async () => {
		vi.mocked(listPeople).mockResolvedValue([
			person({ id: 'live-1', display_name: 'Alan' }),
			person({ id: 'removed-1', display_name: 'Ruth', removed_at: '2026-08-15T00:00:00Z' })
		]);

		mount(AdminPage);

		const rows = await screen.findAllByTestId('admin-person-row');
		expect(rows).toHaveLength(1);
		expect(rows[0]).toHaveTextContent('Alan');
	});

	it('names whose journal a Viewer reads instead of the generic "Reads the journal" (BACKLOG: main admin page)', async () => {
		// `roleLabel` used to be the row's only source of this text, and `strings.admin.roleViewer`
		// is the static "Reads the journal" — accurate only back when a family had exactly one
		// journal. `personSummary` reads the same `journals` array the person detail page already
		// uses, so the row says whose journal instead.
		vi.mocked(listPeople).mockResolvedValue([
			person({
				id: 'viewer-1',
				display_name: 'Bea',
				role: 'viewer',
				roles: ['viewer'],
				journal_id: null,
				journals: [
					journal({
						journal_id: 'journal-grandma',
						journaler_display_name: 'Grandma',
						relation: 'reads'
					})
				]
			})
		]);

		mount(AdminPage);

		const row = await screen.findByTestId('admin-person-row');
		expect(row).toHaveTextContent(strings.admin.readsJournal('Grandma'));
		expect(row).not.toHaveTextContent(strings.admin.roleViewer);
	});

	it('names every journal a multi-journal Viewer reads, not just one', async () => {
		vi.mocked(listPeople).mockResolvedValue([
			person({
				id: 'viewer-1',
				display_name: 'Bea',
				role: 'viewer',
				roles: ['viewer'],
				journal_id: null,
				journals: [
					journal({
						journal_id: 'journal-grandma',
						journaler_display_name: 'Grandma',
						relation: 'reads'
					}),
					journal({ journal_id: 'journal-pops', journaler_display_name: 'Pops', relation: 'reads' })
				]
			})
		]);

		mount(AdminPage);

		const row = await screen.findByTestId('admin-person-row');
		expect(row).toHaveTextContent(strings.admin.readsJournal('Grandma'));
		expect(row).toHaveTextContent(strings.admin.readsJournal('Pops'));
	});

	it('tells the Steward a Viewer with no grant reads nothing, rather than "Reads the journal"', async () => {
		// A Steward can revoke a Viewer's last grant (`grantRevoke`), leaving `roles: ['viewer']`
		// with an empty `journals` array — nothing left for `personSummary` to name, and
		// `strings.admin.roleViewer` ("Reads the journal") would be false for them.
		vi.mocked(listPeople).mockResolvedValue([
			person({
				id: 'viewer-1',
				display_name: 'Bea',
				role: 'viewer',
				roles: ['viewer'],
				journal_id: null,
				journals: []
			})
		]);

		mount(AdminPage);

		const row = await screen.findByTestId('admin-person-row');
		expect(row).toHaveTextContent(strings.admin.readsNothing);
		expect(row).not.toHaveTextContent(strings.admin.roleViewer);
	});

	it('stops naming a read journal once its Journaler is removed', async () => {
		// The backend marks a `reads` entry `retired: true` once its journaler is removed — it
		// stays in `person.journals` (`people/service.py::person_journals` never filters on it;
		// see `test_removed_person_out_carries_retired_on_read_journals` in the backend suite)
		// specifically so the Steward's screen can render it honestly. `readJournals` now excludes
		// retired entries, so a Viewer whose journaler was removed no longer shows "Reads
		// Grandma's journal" — that journal has already left the Viewer's own app.
		vi.mocked(listPeople).mockResolvedValue([
			person({
				id: 'viewer-1',
				display_name: 'Bea',
				role: 'viewer',
				roles: ['viewer'],
				journal_id: null,
				journals: [
					journal({
						journal_id: 'journal-grandma',
						journaler_display_name: 'Grandma',
						relation: 'reads',
						retired: true
					})
				]
			})
		]);

		mount(AdminPage);

		const row = await screen.findByTestId('admin-person-row');
		expect(row).not.toHaveTextContent(strings.admin.readsJournal('Grandma'));
		expect(row).toHaveTextContent(strings.admin.readsNothing);
	});

	it('hides the removed disclosure entirely when nobody has been removed', async () => {
		vi.mocked(listPeople).mockResolvedValue([person()]);

		mount(AdminPage);

		await screen.findByTestId('admin-people');
		expect(screen.queryByTestId('admin-removed-people')).not.toBeInTheDocument();
	});

	it('lists more than one removed person, each linking back to their own page', async () => {
		vi.mocked(listPeople).mockResolvedValue([
			person({ id: 'r-1', display_name: 'Ruth', removed_at: '2026-08-10T00:00:00Z' }),
			person({ id: 'r-2', display_name: 'Sam', removed_at: '2026-08-15T00:00:00Z' })
		]);

		mount(AdminPage);

		await fireEvent.click(await screen.findByTestId('admin-removed-people'));
		const removedRows = screen.getAllByTestId('admin-removed-person-row');
		expect(removedRows).toHaveLength(2);
		expect(removedRows.map((row) => row.textContent)).toEqual([
			expect.stringContaining('Ruth'),
			expect.stringContaining('Sam')
		]);
		expect(removedRows.map((row) => row.getAttribute('href'))).toEqual([
			'/admin/people/r-1',
			'/admin/people/r-2'
		]);
	});

	it('formats a removed_at from earlier today without throwing (same-day boundary)', async () => {
		const now = new Date();
		const removedToday = new Date(now.getFullYear(), now.getMonth(), now.getDate(), 1, 0, 0);
		vi.mocked(listPeople).mockResolvedValue([
			person({ id: 'r-1', display_name: 'Ruth', removed_at: removedToday.toISOString() })
		]);

		mount(AdminPage);

		await fireEvent.click(await screen.findByTestId('admin-removed-people'));
		// formatDate has no "today"/"yesterday" special-casing (unlike lastSeenLabel) — it always
		// renders a plain day/month, even for a removal that happened minutes ago.
		expect(screen.getByTestId('admin-removed-person-row')).toHaveTextContent(
			strings.admin.removedOn(
				new Intl.DateTimeFormat(undefined, { day: 'numeric', month: 'long' }).format(removedToday)
			)
		);
	});

	it('shows the export link only for a live person who writes a journal, not for a viewer', async () => {
		vi.mocked(listPeople).mockResolvedValue([
			person({ id: 'writer', display_name: 'Alan', role: 'journaler', journal_id: 'journal-a' }),
			person({ id: 'viewer', display_name: 'Bea', role: 'viewer', journal_id: null, journals: [] })
		]);

		mount(AdminPage);

		const rows = await screen.findAllByTestId('admin-person-row');
		expect(
			rows[0].parentElement?.querySelector('[data-testid="admin-person-export-link"]')
		).not.toBeNull();
		expect(
			rows[1].parentElement?.querySelector('[data-testid="admin-person-export-link"]')
		).toBeNull();
	});
});

describe('the new-Viewer journal picker excludes removed Journalers', () => {
	it('offers a live journaler but not a removed one, and not a bare viewer', async () => {
		vi.mocked(listPeople).mockResolvedValue([
			person({ id: 'live-writer', display_name: 'Alan', journal_id: 'journal-a' }),
			person({
				id: 'removed-writer',
				display_name: 'Ruth',
				journal_id: 'journal-r',
				removed_at: '2026-08-15T00:00:00Z'
			}),
			person({ id: 'viewer', display_name: 'Bea', role: 'viewer', journal_id: null, journals: [] })
		]);

		mount(AdminPage);

		await fireEvent.click(await screen.findByTestId('admin-add-viewer'));
		const select = screen.getByTestId<HTMLSelectElement>('admin-viewer-journal');
		const options = Array.from(select.options).map((option) => option.textContent);

		expect(options).toEqual(['Alan']);
	});

	it('disables the create button when nothing is grantable — every candidate removed or role-ineligible', async () => {
		vi.mocked(listPeople).mockResolvedValue([
			person({
				id: 'removed-writer',
				display_name: 'Ruth',
				journal_id: 'journal-r',
				removed_at: '2026-08-15T00:00:00Z'
			})
		]);

		mount(AdminPage);

		await fireEvent.click(await screen.findByTestId('admin-add-viewer'));
		// A removed person still renders their own "People you took out" row, but nothing is left
		// in the live list to seed the viewer form's own required-field/disabled check.
		expect(screen.queryByTestId('admin-person-row')).not.toBeInTheDocument();
		expect(screen.getByTestId<HTMLButtonElement>('admin-viewer-submit').disabled).toBe(true);
	});
});

describe('re-fetching after the child person page removed or restored somebody', () => {
	it('a second mount (the shape of navigating back to /admin) re-derives live/removed from the fresh fetch', async () => {
		vi.mocked(listPeople).mockResolvedValueOnce([
			person({ id: 'p-1', display_name: 'Ruth', journal_id: 'journal-r' })
		]);

		const first = mount(AdminPage);
		const firstRows = await screen.findAllByTestId('admin-person-row');
		expect(firstRows).toHaveLength(1);
		first.unmount();

		vi.mocked(listPeople).mockResolvedValueOnce([
			person({
				id: 'p-1',
				display_name: 'Ruth',
				journal_id: 'journal-r',
				removed_at: '2026-08-20T00:00:00Z'
			})
		]);

		mount(AdminPage);

		expect(await screen.findByText(strings.admin.noPeople)).toBeInTheDocument();
		await fireEvent.click(screen.getByTestId('admin-removed-people'));
		expect(screen.getByTestId('admin-removed-person-row')).toHaveTextContent('Ruth');
	});
});
