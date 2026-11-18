import { fireEvent, render as mount, screen } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import FactsPage from '../../routes/admin/journals/[id]/facts/+page.svelte';
import { confirmFact, listJournalFacts, trashFact, type LifeFact } from '#lib/api/facts.ts';
import { listPeople } from '#lib/api/admin.ts';
import { getJournal } from '#lib/api/adminPrompts.ts';
import { strings } from '#lib/strings.ts';

/**
 * The Steward's panel, and the one screen where a Viewer's suggestion is acted on.
 *
 * What actually matters here is that an unconfirmed guess stays *out* of the Details table:
 * `buildContext` already refuses to personalize a question with one, and a panel that mixed
 * the two would invite a Steward to trust something the engine does not.
 *
 * Sits here rather than beside the route for the same reason as `aboutPage.svelte.test.ts`,
 * plus the route's own directory is `[id]`.
 */

vi.mock('$app/state', () => ({ page: { params: { id: 'journal-1' } } }));
vi.mock('$app/paths', () => import('#lib/testing/appPaths.ts').then((m) => m.appPaths()));
vi.mock('#lib/api/admin.ts', () => ({ listPeople: vi.fn() }));
vi.mock('#lib/api/adminPrompts.ts', () => ({ getJournal: vi.fn() }));
vi.mock('#lib/api/facts.ts', () => ({
	listJournalFacts: vi.fn(),
	saveJournalFact: vi.fn(),
	patchJournalFact: vi.fn(),
	confirmFact: vi.fn(),
	trashFact: vi.fn()
}));

function fact(over: Partial<LifeFact> & Pick<LifeFact, 'id' | 'name'>): LifeFact {
	return {
		journal_id: 'journal-1',
		kind: 'person',
		role: null,
		relation: null,
		birth_year: null,
		death_year: null,
		start_year: null,
		end_year: null,
		details: {},
		status: 'confirmed',
		suggested_by_person_id: null,
		created_at: '2026-01-01T00:00:00Z',
		updated_at: '2026-01-01T00:00:00Z',
		deleted_at: null,
		rev: 1,
		...over
	};
}

const ALAN = fact({ id: 'f-alan', name: 'Alan', relation: 'sibling', birth_year: 1938 });
const DAYTON = fact({ id: 'f-town', name: 'Dayton', role: 'hometown', kind: 'place' });
const RUTH_SUGGESTED = fact({
	id: 'f-ruth',
	name: 'Ruth',
	relation: 'sibling',
	birth_year: 1944,
	status: 'suggested',
	suggested_by_person_id: 'person-viewer'
});

beforeEach(() => {
	vi.clearAllMocks();
	vi.mocked(getJournal).mockResolvedValue({
		id: 'journal-1',
		journaler_person_id: 'person-jo',
		journaler_display_name: 'Marjorie',
		title: "Marjorie's journal",
		default_audience_id: null,
		cadence: 'off',
		cadence_n: null,
		timezone: 'UTC',
		created_at: '2026-01-01T00:00:00Z'
	});
	vi.mocked(listPeople).mockResolvedValue([
		{
			id: 'person-jo',
			display_name: 'Marjorie',
			role: 'journaler',
			journal_id: 'journal-1',
			email: null,
			phone: null,
			device_count: 1,
			link_state: 'used',
			created_at: '2026-01-01T00:00:00Z'
		},
		{
			id: 'person-viewer',
			display_name: 'Kim',
			role: 'viewer',
			journal_id: 'journal-1',
			email: null,
			phone: null,
			device_count: 1,
			link_state: 'used',
			created_at: '2026-01-01T00:00:00Z'
		}
	] as unknown as Awaited<ReturnType<typeof listPeople>>);
});

describe('the suggestion inbox', () => {
	it('admin facts page lists suggestions separately', async () => {
		vi.mocked(listJournalFacts).mockResolvedValue([RUTH_SUGGESTED, ALAN, DAYTON]);

		mount(FactsPage);

		const inbox = await screen.findAllByTestId('admin-facts-suggestion');
		expect(inbox).toHaveLength(1);
		expect(inbox[0]).toHaveTextContent('Ruth');
		expect(inbox[0]).toHaveTextContent(strings.facts.suggestedBy('Kim'));

		// Two confirmed rows, and the suggestion is in neither of them.
		const rows = screen.getAllByTestId('admin-fact-row');
		expect(rows).toHaveLength(2);
		for (const row of rows) expect(row).not.toHaveTextContent('Ruth');
	});

	it('admin facts confirm calls confirmFact', async () => {
		vi.mocked(listJournalFacts)
			.mockResolvedValueOnce([RUTH_SUGGESTED, ALAN])
			.mockResolvedValue([{ ...RUTH_SUGGESTED, status: 'confirmed' }, ALAN]);
		vi.mocked(confirmFact).mockResolvedValue({ ...RUTH_SUGGESTED, status: 'confirmed' });

		mount(FactsPage);
		await fireEvent.click(await screen.findByTestId('admin-facts-confirm'));

		expect(confirmFact).toHaveBeenCalledWith('f-ruth');
		await vi.waitFor(() =>
			expect(screen.getByTestId('admin-facts-suggestions-empty')).toBeInTheDocument()
		);
		expect(screen.getAllByTestId('admin-fact-row')).toHaveLength(2);
	});

	it('admin facts decline soft-deletes', async () => {
		vi.mocked(listJournalFacts).mockResolvedValueOnce([RUTH_SUGGESTED]).mockResolvedValue([]);
		vi.mocked(trashFact).mockResolvedValue({
			...RUTH_SUGGESTED,
			deleted_at: '2026-07-30T00:00:00Z'
		});

		mount(FactsPage);
		const suggestion = await screen.findByTestId('admin-facts-suggestion');
		// The copy has to say where it goes before the tap, not after.
		expect(suggestion).toHaveTextContent(strings.facts.declineExplain);
		expect(strings.facts.declineExplain).toContain('trash');

		await fireEvent.click(screen.getByTestId('admin-facts-decline'));

		expect(trashFact).toHaveBeenCalledWith('f-ruth');
		await vi.waitFor(() =>
			expect(screen.getByTestId('admin-facts-suggestions-empty')).toBeInTheDocument()
		);
	});
});

describe('the details table', () => {
	it('groups the singleton roles ahead of the relations', async () => {
		vi.mocked(listJournalFacts).mockResolvedValue([ALAN, DAYTON]);

		mount(FactsPage);

		const headings = await screen.findAllByTestId('admin-facts-group-heading');
		expect(headings.map((heading) => heading.textContent)).toEqual([
			strings.facts.roleHometownHeading,
			strings.prompts.relationLabels['sibling']
		]);
	});

	it('asks again before removing, and removing is a trash call', async () => {
		vi.mocked(listJournalFacts).mockResolvedValue([ALAN]);
		vi.mocked(trashFact).mockResolvedValue({ ...ALAN, deleted_at: '2026-07-30T00:00:00Z' });

		mount(FactsPage);
		await fireEvent.click(await screen.findByTestId('admin-fact-remove'));

		// The first tap only explains — this writes into somebody else's journal.
		expect(trashFact).not.toHaveBeenCalled();
		expect(screen.getByTestId('admin-fact-remove-confirm')).toHaveTextContent(
			strings.facts.removeConfirm('Alan')
		);

		await fireEvent.click(screen.getByTestId('admin-fact-remove-yes'));
		expect(trashFact).toHaveBeenCalledWith('f-alan');
	});
});
