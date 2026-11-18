import { fireEvent, render as mount, screen } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import AudiencesPage from '../../routes/admin/audiences/+page.svelte';
import { deleteAudience, listAudiences, listPeople, updateAudience } from '#lib/api/admin.ts';
import type { AdminAudience, AdminPerson } from '#lib/api/admin.ts';
import { ApiError } from '#lib/api/client.ts';
import { strings } from '#lib/strings.ts';

/**
 * Backlog #15: every action on the groups screen ends in `refresh()`, and `refresh()` used to
 * reseed the `names` record — the local state behind each group's rename input — from the
 * server unconditionally. Toggling a membership box in one group therefore wiped an unsaved
 * rename in another. These tests pin both halves of the invariant: an edited field survives a
 * refresh nobody asked it to react to, and an unedited one still tracks the server.
 */

vi.mock('#lib/api/admin.ts', () => ({
	listPeople: vi.fn(),
	listAudiences: vi.fn(),
	createAudience: vi.fn(),
	updateAudience: vi.fn(),
	deleteAudience: vi.fn(),
	setDefaultAudience: vi.fn()
}));

function person(overrides: Partial<AdminPerson> = {}): AdminPerson {
	const role = overrides.role ?? 'viewer';
	return {
		id: 'viewer-1',
		display_name: 'Ann',
		is_steward: false,
		email: null,
		roles: [role],
		role,
		journal_id: 'journal-1',
		device_count: 0,
		latest_link_state: null,
		nudge: true,
		digest: true,
		answered: true,
		asked: true,
		journals: [],
		default_surface: null,
		removed_at: null,
		...overrides
	};
}

function audience(overrides: Partial<AdminAudience> = {}): AdminAudience {
	return {
		id: 'audience-1',
		journal_id: 'journal-1',
		name: 'Family',
		member_ids: [],
		is_default: true,
		shared_entry_count: 0,
		...overrides
	};
}

const family = audience({ id: 'audience-1', name: 'Family' });
const friends = audience({ id: 'audience-2', name: 'Friends', is_default: false });

beforeEach(() => {
	vi.clearAllMocks();
	vi.mocked(listPeople).mockResolvedValue([
		person({ id: 'journaler-1', display_name: 'Grandma', role: 'journaler' }),
		person()
	]);
	vi.mocked(updateAudience).mockResolvedValue(friends);
});

describe('renaming a group', () => {
	it('an in-progress rename survives a refresh triggered by a different group', async () => {
		vi.mocked(listAudiences)
			.mockResolvedValueOnce([family, friends])
			// What the second load sees after the membership toggle below: the rename the Steward
			// is still typing has not been saved, so the server still says "Family".
			.mockResolvedValue([family, { ...friends, member_ids: ['viewer-1'] }]);

		mount(AudiencesPage);
		const nameInputs = await screen.findAllByTestId<HTMLInputElement>('audience-name');
		expect(nameInputs).toHaveLength(2);

		await fireEvent.input(nameInputs[0], { target: { value: 'Close family' } });
		expect(nameInputs[0].value).toBe('Close family');

		// Adding Ann to the *other* group — an action the rename field was never asked to react
		// to — runs refresh() and reseeds `names`.
		const memberBoxes = await screen.findAllByTestId<HTMLInputElement>('audience-member');
		await fireEvent.click(memberBoxes[1]);

		// The new member summary only renders once that refresh has landed and re-rendered.
		expect(await screen.findByText(strings.audiences.memberJust('Ann'))).toBeInTheDocument();
		expect(nameInputs[0].value).toBe('Close family');
	});

	it('an untouched rename field still picks up a name changed elsewhere', async () => {
		vi.mocked(listAudiences)
			.mockResolvedValueOnce([family, friends])
			// Another Steward (or another tab) renamed the group between the two loads.
			.mockResolvedValue([
				{ ...family, name: 'Family circle' },
				{ ...friends, member_ids: ['viewer-1'] }
			]);

		mount(AudiencesPage);
		const nameInputs = await screen.findAllByTestId<HTMLInputElement>('audience-name');
		expect(nameInputs[0].value).toBe('Family');

		const memberBoxes = await screen.findAllByTestId<HTMLInputElement>('audience-member');
		await fireEvent.click(memberBoxes[1]);

		expect(await screen.findByText(strings.audiences.memberJust('Ann'))).toBeInTheDocument();
		expect(nameInputs[0].value).toBe('Family circle');
	});

	it('a rejected rename keeps the typed value, and it still survives a later unrelated refresh', async () => {
		vi.mocked(listAudiences)
			.mockResolvedValueOnce([family, friends])
			.mockResolvedValue([family, { ...friends, member_ids: ['viewer-1'] }]);
		vi.mocked(updateAudience).mockImplementation(async (_id, patch) => {
			if ('name' in patch) throw new ApiError(422, 'Name is required.');
			return { ...friends, member_ids: ['viewer-1'] };
		});

		mount(AudiencesPage);
		const nameInputs = await screen.findAllByTestId<HTMLInputElement>('audience-name');
		await fireEvent.input(nameInputs[0], { target: { value: 'Close family' } });
		await fireEvent.click((await screen.findAllByTestId('audience-save'))[0]);

		// `save()` only calls `refresh()` on success, so the failed rename never even reaches
		// `reseedRecord` here — the typed value is simply never overwritten.
		expect(await screen.findByTestId('audience-error')).toHaveTextContent('Name is required.');
		expect(nameInputs[0].value).toBe('Close family');

		// A later, unrelated refresh (toggling the other group's membership) must not reseed it
		// away either — the server still has the old name, which is exactly what previousAudiences
		// captures, so the typed value still reads as "in flight".
		const memberBoxes = await screen.findAllByTestId<HTMLInputElement>('audience-member');
		await fireEvent.click(memberBoxes[1]);

		expect(await screen.findByText(strings.audiences.memberJust('Ann'))).toBeInTheDocument();
		expect(nameInputs[0].value).toBe('Close family');
	});

	it("drops a deleted group's field while a sibling's in-flight rename survives the same reload", async () => {
		vi.mocked(listAudiences)
			.mockResolvedValueOnce([family, friends])
			// 'friends' was deleted between loads; 'family' is unchanged on the server.
			.mockResolvedValue([family]);
		vi.mocked(deleteAudience).mockResolvedValue(undefined);

		mount(AudiencesPage);
		const nameInputs = await screen.findAllByTestId<HTMLInputElement>('audience-name');
		expect(nameInputs).toHaveLength(2);

		await fireEvent.input(nameInputs[0], { target: { value: 'Close family' } });

		// Deleting the *other* group is what triggers the refresh here, not a rename of it.
		await fireEvent.click((await screen.findAllByTestId('audience-delete'))[1]);
		await fireEvent.click(await screen.findByTestId('audience-delete-yes'));

		await expect.poll(() => screen.queryAllByTestId('audience-group').length).toBe(1);
		expect(nameInputs[0].value).toBe('Close family');
	});
});
