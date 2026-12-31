import { fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import ImportPage from '../../routes/admin/import/+page.svelte';
import { ApiError } from '#lib/api/client.ts';
import { downloadArchive } from '#lib/api/export.ts';
import {
	applyImport,
	previewImport,
	type ImportCounts,
	type ImportPerson,
	type ImportPlan,
	type ImportResult
} from '#lib/api/imports.ts';

/**
 * `admin/import/+page.svelte` is the one route in this phase whose stateful decision logic
 * (`setAction`/`setLocalPerson`/`setRestoreGrant`) lives inline rather than in a `#lib` shell —
 * unlike every other admin screen (see `factsPage.svelte.test.ts`, which mounts its route the
 * same way). Mounted directly here so that logic actually has a test surface.
 */

vi.mock('#lib/api/imports.ts', () => ({ previewImport: vi.fn(), applyImport: vi.fn() }));
vi.mock('#lib/api/export.ts', () => ({
	downloadArchive: vi.fn(),
	entryExportUrl: (entryId: string) => `/api/entries/${entryId}/export`
}));

function person(overrides: Partial<ImportPerson> = {}): ImportPerson {
	return {
		archive_person_id: 'p1',
		display_name: 'Ruth',
		match: 'by_id',
		local_person_id: 'p1',
		is_journaler: true,
		has_grant_in_archive: false,
		suggested_action: 'map',
		suggested_restore_grant: false,
		new_audiences: [],
		...overrides
	};
}

function plan(people: ImportPerson[], totals: Partial<ImportCounts> = {}): ImportPlan {
	return {
		format_version: 1,
		archive_instance_id: 'inst-a',
		local_instance_id: 'inst-b',
		same_lineage: false,
		journal_id: 'j1',
		journal_title: "Ruth's journal",
		journaler_display_name: 'Ruth',
		generated_at: '2026-08-01T00:00:00Z',
		totals: { new: 0, updated: 0, identical: 0, conflict: 0, ...totals },
		by_collection: {},
		conflicts: [],
		replacements: [],
		people
	};
}

function result(overrides: Partial<ImportResult> = {}): ImportResult {
	return {
		applied: {},
		totals: { new: 0, updated: 0, identical: 0, conflict: 0 },
		conflict_copy_ids: [],
		created_person_ids: [],
		restored_grant_person_ids: [],
		skipped_person_ids: [],
		dropped_references: 0,
		imported_blob_count: 0,
		preserved_copy_ids: [],
		withheld_memberships: 0,
		...overrides
	};
}

async function renderWithPlan(loadedPlan: ImportPlan): Promise<ReturnType<typeof userEvent.setup>> {
	vi.mocked(previewImport).mockResolvedValue(loadedPlan);
	render(ImportPage);
	const user = userEvent.setup();
	const file = new File(['zip-bytes'], 'archive.zip', { type: 'application/zip' });
	await user.upload(screen.getByTestId('import-file'), file);
	await waitFor(() => expect(screen.getByTestId('import-people')).toBeInTheDocument());
	return user;
}

beforeEach(() => {
	vi.clearAllMocks();
});

describe('admin/import — preview failure', () => {
	it('surfaces the backend detail and clears the loading indicator', async () => {
		vi.mocked(previewImport).mockRejectedValue(
			new ApiError(422, 'That file is not an Evertold archive.')
		);
		render(ImportPage);
		const user = userEvent.setup();
		// user-event filters an upload against the input's `accept` attribute (".zip,application/zip")
		// and silently drops a non-matching file, leaving `input.files` empty — so even though this
		// test is about a *rejected preview*, the file itself still has to look like a zip to reach
		// `chooseFile` at all.
		const file = new File(['not-really-a-zip'], 'archive.zip', { type: 'application/zip' });

		await user.upload(screen.getByTestId('import-file'), file);

		await waitFor(() =>
			expect(screen.getByTestId('import-error')).toHaveTextContent(
				'That file is not an Evertold archive.'
			)
		);
		expect(screen.queryByTestId('import-preview-working')).not.toBeInTheDocument();
		expect(screen.queryByTestId('import-people')).not.toBeInTheDocument();
	});
});

describe('admin/import — restore_grant survives an action round trip', () => {
	it('keeps the restore-grant tick after leaving and returning to map', async () => {
		const target = person({
			archive_person_id: 'p1',
			is_journaler: true,
			local_person_id: 'local-1',
			has_grant_in_archive: true,
			suggested_action: 'map',
			suggested_restore_grant: true
		});
		await renderWithPlan(plan([target]));

		const restoreCheckbox = screen.getByTestId('import-person-restore-grant') as HTMLInputElement;
		expect(restoreCheckbox).toBeChecked();

		const actionSelect = screen.getByTestId('import-person-action');
		await fireEvent.change(actionSelect, { target: { value: 'create' } });
		await fireEvent.change(actionSelect, { target: { value: 'map' } });

		// The Steward ticked "restore" once; a detour through "create" and back must not be able
		// to un-tick it — `setAction` never touches `restore_grant`, since the backend honours it
		// for a `create` decision too (`resolve_id_map` collects it before branching on action).
		const restoreCheckboxAfter = screen.getByTestId(
			'import-person-restore-grant'
		) as HTMLInputElement;
		expect(restoreCheckboxAfter).toBeChecked();
	});
});

describe('admin/import — map target is never guessed at', () => {
	it('leaves a create-suggested person unmapped rather than pre-filling a local person', async () => {
		const journaler = person({
			archive_person_id: 'j',
			is_journaler: true,
			local_person_id: 'local-j',
			suggested_action: 'map'
		});
		const newPerson = person({
			archive_person_id: 'p2',
			display_name: 'Mystery Cousin',
			is_journaler: false,
			match: 'none',
			local_person_id: null,
			suggested_action: 'create'
		});
		await renderWithPlan(plan([journaler, newPerson]));

		const actionSelects = screen.getAllByTestId('import-person-action');
		expect(actionSelects).toHaveLength(2);
		await fireEvent.change(actionSelects[1], { target: { value: 'map' } });

		// `setAction` leaves `local_person_id` blank for a person with none of their own — a
		// brand-new archive person is never silently pre-mapped onto whoever happens to be
		// `localOptions[0]` (which could be the journaler themselves). `decisionProblem` then
		// blocks the Import button until the Steward actually chooses someone.
		const localSelects = screen.getAllByTestId('import-person-local');
		expect(localSelects).toHaveLength(2);
		expect((localSelects[1] as HTMLSelectElement).value).toBe('');
		expect(screen.getByTestId('import-problem')).toBeInTheDocument();
	});
});

describe('admin/import — ambiguous match has no real dropdown candidates (risk item 2)', () => {
	it('offers only the placeholder plus whatever other person already claims an id', async () => {
		const journaler = person({
			archive_person_id: 'j',
			is_journaler: true,
			local_person_id: 'local-j',
			suggested_action: 'map'
		});
		const ambiguous = person({
			archive_person_id: 'p2',
			display_name: 'Pat',
			is_journaler: false,
			match: 'ambiguous',
			local_person_id: null,
			suggested_action: 'create'
		});
		await renderWithPlan(plan([journaler, ambiguous]));

		const actionSelects = screen.getAllByTestId('import-person-action');
		await fireEvent.change(actionSelects[1], { target: { value: 'map' } });

		const ambiguousLocalSelect = screen.getAllByTestId(
			'import-person-local'
		)[1] as HTMLSelectElement;
		const optionValues = Array.from(ambiguousLocalSelect.options).map((option) => option.value);

		// Pat's two real same-name candidates never appear: `localPeopleOptions` only draws from
		// people whose *own* local_person_id is non-null, and an ambiguous match's is null by
		// definition. The Steward has no way to resolve Pat to either real candidate from here.
		expect(optionValues).toEqual(['', 'local-j']);
	});
});

describe('admin/import — conflict-copy download failure', () => {
	it('keeps the result panel up when a single conflict-copy download rejects', async () => {
		const onlyPerson = person({
			archive_person_id: 'j',
			is_journaler: true,
			local_person_id: 'local-j'
		});
		vi.mocked(downloadArchive).mockRejectedValue(new Error('boom'));
		vi.mocked(applyImport).mockResolvedValue(
			result({
				totals: { new: 1, updated: 0, identical: 0, conflict: 1 },
				conflict_copy_ids: ['entry-1']
			})
		);
		const user = await renderWithPlan(plan([onlyPerson], { new: 1 }));

		await user.click(screen.getByTestId('import-submit'));
		await waitFor(() => expect(screen.getByTestId('import-result')).toBeInTheDocument());

		await user.click(screen.getByTestId('import-result-conflict-link'));

		expect(downloadArchive).toHaveBeenCalledWith('/api/entries/entry-1/export', 'memory.zip');
		expect(screen.getByTestId('import-result')).toBeInTheDocument();
	});
});

describe('admin/import — conflict-copy download busy state', () => {
	it('marks only the pressed copy, runs once, and frees every link when it fails', async () => {
		let reject: (reason: Error) => void = () => {};
		vi.mocked(downloadArchive).mockReturnValue(
			new Promise((_, fail) => {
				reject = fail;
			})
		);
		vi.mocked(applyImport).mockResolvedValue(result({ conflict_copy_ids: ['entry-1', 'entry-2'] }));
		const user = await renderWithPlan(plan([person()], { conflict: 2 }));
		await user.click(screen.getByTestId('import-submit'));
		const [first, second] = await screen.findAllByTestId('import-result-conflict-link');

		await fireEvent.click(first!);
		await fireEvent.click(first!);

		expect(downloadArchive).toHaveBeenCalledTimes(1);
		expect(first).toHaveAttribute('data-busy');
		expect(second).not.toHaveAttribute('data-busy');
		expect(second).toBeDisabled();

		reject(new Error('boom'));

		await waitFor(() => expect(first).toBeEnabled());
		expect(second).toBeEnabled();
		expect(first).not.toHaveAttribute('data-busy');
	});
});

describe('admin/import — duplicate map blocks submit', () => {
	it('disables Import and names the problem when two people target the same local person', async () => {
		const journaler = person({
			archive_person_id: 'j',
			is_journaler: true,
			local_person_id: 'local-j',
			suggested_action: 'map'
		});
		const viewer = person({
			archive_person_id: 'v1',
			display_name: 'Uncle Sam',
			is_journaler: false,
			match: 'by_name',
			local_person_id: 'local-v',
			suggested_action: 'map'
		});
		await renderWithPlan(plan([journaler, viewer], { updated: 1 }));

		const localSelects = screen.getAllByTestId('import-person-local');
		await fireEvent.change(localSelects[1], { target: { value: 'local-j' } });

		expect(screen.getByTestId('import-problem')).toBeInTheDocument();
		expect(screen.getByTestId('import-submit')).toBeDisabled();
	});
});

describe('admin/import — replaced memories and new audiences', () => {
	const row = (key: string, title: string) => ({
		collection: 'entries',
		key,
		title,
		reason: 'The archive is newer.'
	});

	it('renders a replacements section with one row per replaced memory', async () => {
		await renderWithPlan({
			...plan([person()]),
			replacements: [row('e1', 'Boat'), row('e2', 'Farm')]
		});

		expect(screen.getByTestId('import-replacements')).toBeInTheDocument();
		expect(screen.getAllByTestId('import-replacement-row')).toHaveLength(2);
	});

	it('omits the replacements section when nothing is replaced', async () => {
		await renderWithPlan(plan([person()]));

		expect(screen.queryByTestId('import-replacements')).not.toBeInTheDocument();
	});

	it('names the new audiences under the restore box', async () => {
		const joiner = person({
			has_grant_in_archive: true,
			new_audiences: ['Everyone']
		});
		await renderWithPlan(plan([joiner]));

		expect(screen.getByTestId('import-person-new-audiences')).toHaveTextContent('Everyone');
	});

	it('reports kept-beside copies and withheld memberships on the result', async () => {
		vi.mocked(applyImport).mockResolvedValue(
			result({ preserved_copy_ids: ['c1', 'c2'], withheld_memberships: 1 })
		);
		const user = await renderWithPlan(plan([person()], { updated: 1 }));

		await user.click(screen.getByTestId('import-submit'));

		const done = await screen.findByTestId('import-result');
		expect(done).toHaveTextContent('Kept 2 earlier versions as private drafts.');
		expect(done).toHaveTextContent('1 group membership was left out');
	});
});
