import { fireEvent, render as mount, screen } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import PersonPage from '../../../routes/admin/people/[id]/+page.svelte';
import { listPeople, setDefaultSurface } from '#lib/api/admin.ts';
import { person, resetPersonPageMocks } from './helpers';

vi.mock('$app/state', () => import('./mocks').then((m) => m.appState()));
vi.mock('$app/navigation', () => import('./mocks').then((m) => m.appNavigation()));
vi.mock('$app/paths', () => import('#lib/testing/appPaths.ts').then((m) => m.appPaths()));
vi.mock('#lib/admin/issued.svelte', () => import('./mocks').then((m) => m.issued()));
vi.mock('#lib/api/admin.ts', () => import('./mocks').then((m) => m.adminApi()));
vi.mock('#lib/api/adminEmail.ts', () => import('./mocks').then((m) => m.adminEmailApi()));

beforeEach(resetPersonPageMocks);

describe('the landing surface picker', () => {
	it('is hidden for a single-role person', async () => {
		vi.mocked(listPeople).mockResolvedValue([
			person({
				is_steward: false,
				journals: [
					{
						journal_id: 'journal-1',
						journal_title: "Grandma's journal",
						journaler_display_name: 'Grandma',
						relation: 'writes',
						retired: false
					}
				]
			})
		]);

		mount(PersonPage);

		await screen.findByTestId('person-name');
		expect(screen.queryByTestId('surface-auto')).not.toBeInTheDocument();
	});

	it('is hidden for an ordinary Steward with no journal of their own (the boundary at exactly 1)', async () => {
		// `multiRole` is `person.roles.length > 1`. The single-role test above pins a bare
		// Journaler; this pins a bare Steward — the far more common shape in practice, since
		// most Stewards write nothing.
		vi.mocked(listPeople).mockResolvedValue([
			person({ is_steward: true, role: 'steward', journals: [] })
		]);

		mount(PersonPage);

		await screen.findByTestId('person-name');
		expect(screen.queryByTestId('surface-auto')).not.toBeInTheDocument();
	});

	it('renders for a non-Steward who both writes and reads (2 journals, no Steward leg)', async () => {
		// Pins the two-role boundary without the Steward flag contributing at all, unlike every
		// other test in this block.
		vi.mocked(listPeople).mockResolvedValue([
			person({
				is_steward: false,
				roles: ['journaler', 'viewer'],
				journals: [
					{
						journal_id: 'journal-1',
						journal_title: "Grandma's journal",
						journaler_display_name: 'Grandma',
						relation: 'writes',
						retired: false
					},
					{
						journal_id: 'journal-2',
						journal_title: "Sibling's journal",
						journaler_display_name: 'Sibling',
						relation: 'reads',
						retired: false
					}
				]
			})
		]);

		mount(PersonPage);

		expect(await screen.findByTestId('surface-auto')).toBeInTheDocument();
	});

	it('renders for a Steward who also writes, with the matching radio checked', async () => {
		vi.mocked(listPeople).mockResolvedValue([
			person({
				is_steward: true,
				roles: ['journaler', 'steward'],
				default_surface: 'journal',
				journals: [
					{
						journal_id: 'journal-1',
						journal_title: "Grandma's journal",
						journaler_display_name: 'Grandma',
						relation: 'writes',
						retired: false
					}
				]
			})
		]);

		mount(PersonPage);

		expect(await screen.findByTestId<HTMLInputElement>('surface-journal')).toBeChecked();
		expect(screen.getByTestId<HTMLInputElement>('surface-auto').checked).toBe(false);
		expect(screen.getByTestId('surface-admin')).toBeInTheDocument();
		expect(screen.getByTestId('surface-feed')).toBeInTheDocument();
	});

	it('PATCHes and re-renders from the response, with no full page refetch', async () => {
		const multiRolePerson = person({
			is_steward: true,
			roles: ['journaler', 'steward'],
			default_surface: null,
			journals: [
				{
					journal_id: 'journal-1',
					journal_title: "Grandma's journal",
					journaler_display_name: 'Grandma',
					relation: 'writes',
					retired: false
				}
			]
		});
		vi.mocked(listPeople).mockResolvedValue([multiRolePerson]);
		vi.mocked(setDefaultSurface).mockResolvedValue({
			...multiRolePerson,
			default_surface: 'journal'
		});

		mount(PersonPage);
		const journalRadio = await screen.findByTestId<HTMLInputElement>('surface-journal');
		expect(journalRadio.checked).toBe(false);

		await fireEvent.click(journalRadio);

		expect(setDefaultSurface).toHaveBeenCalledWith('person-1', 'journal');
		expect(await screen.findByTestId<HTMLInputElement>('surface-journal')).toBeChecked();
		expect(listPeople).toHaveBeenCalledTimes(1);
	});
});
