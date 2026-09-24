import { render as mount, screen } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import PersonPage from '../../../routes/admin/people/[id]/+page.svelte';
import { listPeople } from '$lib/api/admin';
import { strings } from '$lib/strings';
import { person, resetPersonPageMocks } from './helpers';

vi.mock('$app/state', () => import('./mocks').then((m) => m.appState()));
vi.mock('$app/navigation', () => import('./mocks').then((m) => m.appNavigation()));
vi.mock('$app/paths', () => import('./mocks').then((m) => m.appPaths()));
vi.mock('$lib/admin/issued.svelte', () => import('./mocks').then((m) => m.issued()));
vi.mock('$lib/api/admin', () => import('./mocks').then((m) => m.adminApi()));
vi.mock('$lib/api/adminEmail', () => import('./mocks').then((m) => m.adminEmailApi()));

beforeEach(resetPersonPageMocks);

describe('what they do here', () => {
	it('lists every relationship, in order', async () => {
		vi.mocked(listPeople).mockResolvedValue([
			person({
				is_steward: true,
				roles: ['journaler', 'viewer', 'steward'],
				journals: [
					{
						journal_id: 'journal-own',
						journal_title: "Grandma's journal",
						journaler_display_name: 'Grandma',
						relation: 'writes',
						retired: false
					},
					{
						journal_id: 'journal-b',
						journal_title: "Bea's journal",
						journaler_display_name: 'Bea',
						relation: 'reads',
						retired: false
					}
				]
			})
		]);

		mount(PersonPage);

		const relationships = await screen.findByTestId('person-relationships');
		const items = relationships.querySelectorAll('li');
		expect(items).toHaveLength(3);
		expect(items[0]).toHaveTextContent(strings.admin.writesJournal);
		expect(items[1]).toHaveTextContent(strings.admin.readsJournal('Bea'));
		expect(items[2]).toHaveTextContent(strings.admin.isSteward);
	});

	it('does not repeat the generic role badge above the named relationships list', async () => {
		// The header used to render `roleLabel(person)` (a generic "Reads the journal") directly
		// above `person-relationships`, which names the same relationship ("Reads Grandma's
		// journal"). For a single-relationship person that put the same fact on the page twice.
		vi.mocked(listPeople).mockResolvedValue([
			person({
				role: 'viewer',
				roles: ['viewer'],
				journals: [
					{
						journal_id: 'journal-own',
						journal_title: "Grandma's journal",
						journaler_display_name: 'Grandma',
						relation: 'reads',
						retired: false
					}
				]
			})
		]);

		mount(PersonPage);

		const relationships = await screen.findByTestId('person-relationships');
		expect(relationships).toHaveTextContent(strings.admin.readsJournal('Grandma'));
		expect(screen.queryByText(strings.admin.roleViewer)).not.toBeInTheDocument();
	});

	it("stops naming a read journal on this person's own page once its Journaler is removed", async () => {
		// Same fix as `people/journals.test.ts::readJournals` and `adminPage.svelte.test.ts`, pinned here at
		// the real-DOM layer: a Viewer's own detail page no longer names a journal whose journaler
		// has been removed — that access is already gone.
		vi.mocked(listPeople).mockResolvedValue([
			person({
				role: 'viewer',
				roles: ['viewer'],
				journals: [
					{
						journal_id: 'journal-own',
						journal_title: "Grandma's journal",
						journaler_display_name: 'Grandma',
						relation: 'reads',
						retired: true
					}
				]
			})
		]);

		mount(PersonPage);

		const relationships = await screen.findByTestId('person-relationships');
		expect(relationships).not.toHaveTextContent(strings.admin.readsJournal('Grandma'));
		expect(relationships).toHaveTextContent(strings.admin.readsNothing);
		expect(relationships.querySelectorAll('li')).toHaveLength(1);
	});

	it('still names the journal a removed Journaler writes, so the export link keeps its context', async () => {
		vi.mocked(listPeople).mockResolvedValue([
			person({
				roles: ['journaler'],
				journals: [
					{
						journal_id: 'journal-own',
						journal_title: "Grandma's journal",
						journaler_display_name: 'Grandma',
						relation: 'writes',
						retired: true
					}
				]
			})
		]);

		mount(PersonPage);

		const relationships = await screen.findByTestId('person-relationships');
		expect(relationships).toHaveTextContent(strings.admin.writesJournal);
	});

	it('renders multiple read-journal entries in journals-array order, not alphabetised (documents current behaviour)', async () => {
		// Risk area 4 from the phase 4 handoff: `readJournals(person)` is a plain `.filter` with
		// no sort, and `{#each readJournals(person) as entry}` renders whatever order that
		// returns — which is whatever order the backend's `journals` array happens to carry.
		// This pins that "Zeta" rendering before "Alan" (an order a Steward would not expect if
		// they assumed alphabetical) is the actual current behaviour, not an oversight in the
		// test fixture.
		vi.mocked(listPeople).mockResolvedValue([
			person({
				roles: ['journaler', 'viewer'],
				journals: [
					{
						journal_id: 'journal-own',
						journal_title: "Grandma's journal",
						journaler_display_name: 'Grandma',
						relation: 'writes',
						retired: false
					},
					{
						journal_id: 'journal-z',
						journal_title: "Zeta's journal",
						journaler_display_name: 'Zeta',
						relation: 'reads',
						retired: false
					},
					{
						journal_id: 'journal-a',
						journal_title: "Alan's journal",
						journaler_display_name: 'Alan',
						relation: 'reads',
						retired: false
					}
				]
			})
		]);

		mount(PersonPage);

		const relationships = await screen.findByTestId('person-relationships');
		const items = relationships.querySelectorAll('li');
		expect(items).toHaveLength(3);
		expect(items[0]).toHaveTextContent(strings.admin.writesJournal);
		expect(items[1]).toHaveTextContent(strings.admin.readsJournal('Zeta'));
		expect(items[2]).toHaveTextContent(strings.admin.readsJournal('Alan'));
	});

	it('shows the prompts and facts links for a Steward who writes, pointing at their own journal', async () => {
		vi.mocked(listPeople).mockResolvedValue([
			person({
				is_steward: true,
				roles: ['journaler', 'steward'],
				journals: [
					{
						journal_id: 'journal-own',
						journal_title: "Grandma's journal",
						journaler_display_name: 'Grandma',
						relation: 'writes',
						retired: false
					}
				]
			})
		]);

		mount(PersonPage);

		// `$app/paths`'s `resolve` is mocked to ignore route params in this file, so the id
		// substitution itself is an e2e concern (`journalIdFromPersonPage` already exercises the
		// real thing) — this pins that a Steward who writes gets both links at all, which the
		// old `person.role === 'journaler'` check denied them.
		expect(await screen.findByTestId('person-prompts-link')).toBeInTheDocument();
		expect(screen.getByTestId('person-facts-link')).toBeInTheDocument();
	});
});
