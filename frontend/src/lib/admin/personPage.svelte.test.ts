import { fireEvent, render as mount, screen } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import PersonPage from '../../routes/admin/people/[id]/+page.svelte';
import { ApiError } from '$lib/api/client';
import { listDevices, listLinks, listPeople, type AdminPerson } from '$lib/api/admin';
import { patchPersonContact } from '$lib/api/adminEmail';
import { takeIssued } from '$lib/admin/issued.svelte';

/**
 * Risk area 3 from the phase 6 handoff: the contact block's autosave (`saveContactEmail`,
 * `toggleNotify` in `routes/admin/people/[id]/+page.svelte`) has no debounce and — the part
 * this file exists to pin — no rollback when `patchPersonContact` rejects. Both handlers only
 * reassign `person` on success; on failure they set the page-level `error` string and leave
 * `person` exactly as it was. Because the inputs are one-way (`checked={person.nudge}`,
 * `value={person.email ?? ''}`, not `bind:`), the DOM keeps whatever the user just typed or
 * clicked — it does not "spring back" to the server value on its own. So a failed save is a
 * *silent* desync: the control visibly shows the user's edit, the server still holds the old
 * value, and the only signal anything went wrong is the generic banner at the top of the page.
 */

vi.mock('$app/state', () => ({ page: { params: { id: 'person-1' } } }));
vi.mock('$app/paths', () => ({ resolve: (path: string) => path }));
vi.mock('$lib/admin/issued.svelte', () => ({ takeIssued: vi.fn() }));
vi.mock('$lib/api/admin', () => ({
	listPeople: vi.fn(),
	listLinks: vi.fn(),
	listDevices: vi.fn(),
	issueLink: vi.fn(),
	qrUrl: vi.fn(),
	revokeDevice: vi.fn()
}));
vi.mock('$lib/api/adminEmail', () => ({
	sendLinkByEmail: vi.fn(),
	patchPersonContact: vi.fn()
}));

function person(overrides: Partial<AdminPerson> = {}): AdminPerson {
	return {
		id: 'person-1',
		display_name: 'Grandma',
		is_steward: false,
		email: 'grandma@example.com',
		role: 'journaler',
		journal_id: null,
		device_count: 0,
		latest_link_state: null,
		nudge: true,
		digest: true,
		answered: true,
		...overrides
	};
}

beforeEach(() => {
	vi.clearAllMocks();
	vi.mocked(takeIssued).mockReturnValue(null);
	vi.mocked(listPeople).mockResolvedValue([person()]);
	vi.mocked(listLinks).mockResolvedValue([]);
	vi.mocked(listDevices).mockResolvedValue([]);
});

describe('contact block autosave with no rollback on a failed PATCH', () => {
	it('a rejected toggle shows the generic error but leaves the checkbox at the user’s click, not the server value', async () => {
		vi.mocked(patchPersonContact).mockRejectedValue(new ApiError(500, 'Something went wrong.'));

		mount(PersonPage);
		const nudgeToggle = await screen.findByTestId<HTMLInputElement>('person-notify-nudge');
		expect(nudgeToggle.checked).toBe(true);

		await fireEvent.click(nudgeToggle);

		expect(patchPersonContact).toHaveBeenCalledWith('person-1', { nudge: false });
		expect(await screen.findByTestId('admin-error')).toHaveTextContent('Something went wrong.');
		// The bug: the checkbox now reads "off" in the DOM even though the server still has
		// nudge=true — `person` was never reassigned, so nothing told the checkbox to revert.
		// A Steward glancing at this screen sees no toggle failed; only the banner (easy to
		// miss, and not tied to which control caused it) says anything is wrong.
		expect(nudgeToggle.checked).toBe(false);
	});

	it('a rejected email save shows the generic error but leaves the input at the typed text, not the server value', async () => {
		vi.mocked(patchPersonContact).mockRejectedValue(new ApiError(500, 'Something went wrong.'));

		mount(PersonPage);
		const emailField = await screen.findByTestId<HTMLInputElement>('person-email');
		expect(emailField.value).toBe('grandma@example.com');

		await fireEvent.change(emailField, { target: { value: 'typo@example.com' } });

		expect(patchPersonContact).toHaveBeenCalledWith('person-1', { email: 'typo@example.com' });
		expect(await screen.findByTestId('admin-error')).toHaveTextContent('Something went wrong.');
		// Same desync as the checkbox case: the field keeps showing the unsent typo rather than
		// reverting to the last value the server actually has.
		expect(emailField.value).toBe('typo@example.com');
	});

	it('a second, successful toggle after a failed one does reach the server with the right payload', async () => {
		vi.mocked(patchPersonContact)
			.mockRejectedValueOnce(new ApiError(500, 'Something went wrong.'))
			.mockResolvedValueOnce(person({ digest: true }));

		mount(PersonPage);
		const digestToggle = await screen.findByTestId<HTMLInputElement>('person-notify-digest');
		await fireEvent.click(digestToggle);
		await screen.findByTestId('admin-error');

		await fireEvent.click(digestToggle);

		expect(patchPersonContact).toHaveBeenNthCalledWith(2, 'person-1', { digest: true });
	});
});
