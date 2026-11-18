import { fireEvent, render as mount, screen } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import PersonPage from '../../../routes/admin/people/[id]/+page.svelte';
import { goto } from '$app/navigation';
import { ApiError } from '#lib/api/client.ts';
import { listDevices, renameDevice, revokeDevice } from '#lib/api/admin.ts';
import { strings } from '#lib/strings.ts';
import { device, resetPersonPageMocks } from './helpers';

vi.mock('$app/state', () => import('./mocks').then((m) => m.appState()));
vi.mock('$app/navigation', () => import('./mocks').then((m) => m.appNavigation()));
vi.mock('$app/paths', () => import('#lib/testing/appPaths.ts').then((m) => m.appPaths()));
vi.mock('#lib/admin/issued.svelte', () => import('./mocks').then((m) => m.issued()));
vi.mock('#lib/api/admin.ts', () => import('./mocks').then((m) => m.adminApi()));
vi.mock('#lib/api/adminEmail.ts', () => import('./mocks').then((m) => m.adminEmailApi()));

beforeEach(resetPersonPageMocks);

/**
 * Backlog #11: device labels used to be derived once from a user-agent substring at
 * claim/login time and were never editable, so two devices of the same kind (e.g. two
 * iPhones) were permanently indistinguishable on this screen.
 */
describe('renaming a device', () => {
	it('an in-progress edit on one device survives a refresh triggered by a different action', async () => {
		vi.mocked(listDevices).mockResolvedValue([
			device({ id: 'd1', label: 'iPhone' }),
			device({ id: 'd2', label: 'iPad' })
		]);
		vi.mocked(revokeDevice).mockResolvedValue(
			device({ id: 'd2', label: 'iPad', is_current: false })
		);

		mount(PersonPage);
		const nameInputs = await screen.findAllByTestId<HTMLInputElement>('device-name');
		expect(nameInputs).toHaveLength(2);

		// Steward starts typing a new label for d1, but has not saved it yet.
		await fireEvent.input(nameInputs[0], { target: { value: "Grandma's new iPhone" } });
		expect(nameInputs[0].value).toBe("Grandma's new iPhone");

		// A completely unrelated action on d2 (revoking it) also calls refresh() — `deviceNames`
		// must not reseed d1 from the server's (now-stale, from the Steward's point of view) label
		// just because an unrelated row changed.
		const revokeButtons = await screen.findAllByTestId<HTMLButtonElement>('device-revoke');
		await fireEvent.click(revokeButtons[1]);

		// Wait for revoke's refresh() to actually finish (its `finally` clears `revoking`) before
		// checking that it left d1's in-flight edit alone.
		await expect.poll(() => revokeButtons[1].disabled).toBe(false);
		expect(nameInputs[0].value).toBe("Grandma's new iPhone");
	});

	it("a whitespace-only label keeps the save button disabled, matching the backend's strip-and-reject rule", async () => {
		vi.mocked(listDevices).mockResolvedValue([device({ id: 'd1', label: 'iPhone' })]);

		mount(PersonPage);
		const nameInput = await screen.findByTestId<HTMLInputElement>('device-name');
		const saveButton = await screen.findByTestId<HTMLButtonElement>('device-rename-save');
		expect(saveButton.disabled).toBe(false);

		await fireEvent.input(nameInput, { target: { value: '   ' } });

		expect(saveButton.disabled).toBe(true);
		expect(renameDevice).not.toHaveBeenCalled();
	});

	it("renaming one device does not touch another device's pending name", async () => {
		vi.mocked(listDevices)
			.mockResolvedValueOnce([
				device({ id: 'd1', label: 'iPhone' }),
				device({ id: 'd2', label: 'iPad' })
			])
			.mockResolvedValueOnce([
				device({ id: 'd1', label: 'Renamed' }),
				device({ id: 'd2', label: 'iPad' })
			]);
		vi.mocked(renameDevice).mockResolvedValue(device({ id: 'd1', label: 'Renamed' }));

		mount(PersonPage);
		const nameInputs = await screen.findAllByTestId<HTMLInputElement>('device-name');
		const saveButtons = await screen.findAllByTestId<HTMLButtonElement>('device-rename-save');

		await fireEvent.input(nameInputs[0], { target: { value: 'Renamed' } });
		await fireEvent.click(saveButtons[0]);

		await expect.poll(() => nameInputs[0].value).toBe('Renamed');
		expect(renameDevice).toHaveBeenCalledWith('d1', 'Renamed');
		expect(renameDevice).not.toHaveBeenCalledWith('d2', expect.anything());
		expect(nameInputs[1].value).toBe('iPad');
	});

	it('shows the server detail and re-enables the button when a rename is rejected (e.g. a race that let a blank through)', async () => {
		vi.mocked(listDevices).mockResolvedValue([device({ id: 'd1', label: 'iPhone' })]);
		vi.mocked(renameDevice).mockRejectedValue(new ApiError(422, "Label can't be blank."));

		mount(PersonPage);
		const nameInput = await screen.findByTestId<HTMLInputElement>('device-name');
		await fireEvent.input(nameInput, { target: { value: 'Something' } });
		const saveButton = await screen.findByTestId<HTMLButtonElement>('device-rename-save');

		await fireEvent.click(saveButton);

		expect(await screen.findByTestId('admin-error')).toHaveTextContent("Label can't be blank.");
		expect(saveButton.disabled).toBe(false);
		expect(screen.queryByTestId('device-renamed')).not.toBeInTheDocument();
	});

	it('saving the same label the device already has still round-trips through the API and confirms', async () => {
		vi.mocked(listDevices).mockResolvedValue([device({ id: 'd1', label: 'iPhone' })]);
		vi.mocked(renameDevice).mockResolvedValue(device({ id: 'd1', label: 'iPhone' }));

		mount(PersonPage);
		const saveButton = await screen.findByTestId('device-rename-save');

		await fireEvent.click(saveButton);

		expect(renameDevice).toHaveBeenCalledWith('d1', 'iPhone');
		expect(await screen.findByTestId('device-renamed')).toBeInTheDocument();
	});

	it('shows what the server stored, not what was typed, when a save is normalised', async () => {
		// `DevicePatch` on the backend strips whitespace before storing
		// (`backend/src/evertold/api/schemas/admin.py`'s `_strip` validator), so a label typed
		// with stray spaces is stored as something other than what the Steward typed.
		// `saveDeviceRename` adopts the response's label rather than leaving the field on the
		// typed text: an unadopted field would look like an in-flight edit to `reseedRecord` on
		// every later refresh, and would sit on the untrimmed text forever.
		vi.mocked(listDevices)
			.mockResolvedValueOnce([
				device({ id: 'd1', label: 'iPhone' }),
				device({ id: 'd2', label: 'iPad' })
			])
			// What renameDevice actually stored: trimmed, not what was sent on the wire.
			.mockResolvedValue([
				device({ id: 'd1', label: 'iPhone 15' }),
				device({ id: 'd2', label: 'iPad' })
			]);
		vi.mocked(renameDevice).mockResolvedValue(device({ id: 'd1', label: 'iPhone 15' }));
		vi.mocked(revokeDevice).mockResolvedValue(
			device({ id: 'd2', label: 'iPad', is_current: false })
		);

		mount(PersonPage);
		const nameInputs = await screen.findAllByTestId<HTMLInputElement>('device-name');
		await fireEvent.input(nameInputs[0], { target: { value: '  iPhone 15  ' } });
		const saveButtons = await screen.findAllByTestId<HTMLButtonElement>('device-rename-save');
		await fireEvent.click(saveButtons[0]);

		await screen.findByTestId('device-renamed');
		expect(renameDevice).toHaveBeenCalledWith('d1', '  iPhone 15  ');
		expect(nameInputs[0].value).toBe('iPhone 15');

		// And it stays agreed with the server: a wholly unrelated refresh (revoking the other
		// device) must not resurrect the typed text as though it were an unsaved edit.
		const revokeButtons = await screen.findAllByTestId<HTMLButtonElement>('device-revoke');
		await fireEvent.click(revokeButtons[1]);
		await expect.poll(() => revokeButtons[1].disabled).toBe(false);
		expect(nameInputs[0].value).toBe('iPhone 15');
	});

	it('a revoked device offers no rename control', async () => {
		// A signed-out row is frozen history — it cannot be renamed or revoked again — so it
		// renders behind the disclosure with no controls at all, unlike a live row.
		vi.mocked(listDevices).mockResolvedValue([
			device({ id: 'd1', label: 'Old iPhone', revoked_at: '2026-08-01T00:00:00Z' })
		]);

		mount(PersonPage);

		expect(await screen.findByTestId('device-revoked')).toBeInTheDocument();
		expect(screen.queryByTestId('device-name')).not.toBeInTheDocument();
		expect(screen.queryByTestId('device-rename-save')).not.toBeInTheDocument();
		expect(screen.queryByTestId('device-revoke')).not.toBeInTheDocument();
	});

	it('signing out the current device leaves for /login instead of refreshing in place', async () => {
		// The just-revoked session is also the cookie authenticating this page's own requests, so
		// a plain `refresh()` after revoking it would 401 and — before this fix — that 401 was
		// swallowed into the generic error banner, leaving the Steward stranded on a page whose
		// own session no longer exists instead of being sent to /login.
		vi.mocked(listDevices).mockResolvedValue([
			device({ id: 'd1', label: 'iPhone', is_current: true })
		]);
		vi.mocked(revokeDevice).mockResolvedValue(
			device({ id: 'd1', label: 'iPhone', is_current: true, revoked_at: '2026-08-05T00:00:00Z' })
		);

		mount(PersonPage);
		const revokeButton = await screen.findByTestId<HTMLButtonElement>('device-revoke');
		await fireEvent.click(revokeButton);

		await expect.poll(() => vi.mocked(goto).mock.calls.length).toBeGreaterThan(0);
		expect(goto).toHaveBeenCalledWith('/login', { replaceState: true });
		// Must not fall through to the generic refresh/error path for the now-dead session.
		expect(listDevices).toHaveBeenCalledTimes(1);
		expect(screen.queryByTestId('admin-error')).not.toBeInTheDocument();
	});
});

describe('device list', () => {
	it('renders a live device inline and a revoked one behind the disclosure', async () => {
		vi.mocked(listDevices).mockResolvedValue([
			device({ id: 'd1', label: 'iPhone', revoked_at: null }),
			device({ id: 'd2', label: 'Old iPad', revoked_at: '2026-08-01T00:00:00Z' })
		]);

		mount(PersonPage);

		expect(await screen.findAllByTestId('device-row')).toHaveLength(1);
		expect(screen.getByTestId('device-previous-disclose')).toHaveTextContent(
			'Signed out before (1)'
		);
		expect(screen.getAllByTestId('device-previous-row')).toHaveLength(1);
	});

	it('hides the disclosure when nothing is revoked', async () => {
		vi.mocked(listDevices).mockResolvedValue([
			device({ id: 'd1', label: 'iPhone', revoked_at: null }),
			device({ id: 'd2', label: 'iPad', revoked_at: null })
		]);

		mount(PersonPage);

		expect(await screen.findAllByTestId('device-row')).toHaveLength(2);
		expect(screen.queryByTestId('device-previous-disclose')).not.toBeInTheDocument();
	});

	it('shows noLiveDevices when every row is revoked', async () => {
		vi.mocked(listDevices).mockResolvedValue([
			device({ id: 'd1', label: 'Old iPhone', revoked_at: '2026-08-01T00:00:00Z' })
		]);

		mount(PersonPage);

		expect(await screen.findByTestId('device-none-live')).toHaveTextContent(
			strings.admin.noLiveDevices
		);
		expect(screen.queryByTestId('device-row')).not.toBeInTheDocument();
		expect(screen.getByTestId('device-previous-disclose')).toBeInTheDocument();
	});

	it('still shows the never-had-a-device empty state', async () => {
		vi.mocked(listDevices).mockResolvedValue([]);

		mount(PersonPage);

		expect(await screen.findByTestId('device-empty')).toHaveTextContent(strings.admin.noDevices);
		expect(screen.queryByTestId('device-previous-disclose')).not.toBeInTheDocument();
	});

	it('pluralises the disclosure summary for more than one signed-out device', async () => {
		vi.mocked(listDevices).mockResolvedValue([
			device({ id: 'd1', label: 'iPhone', revoked_at: null }),
			device({ id: 'd2', label: 'Old iPad', revoked_at: '2026-08-01T00:00:00Z' }),
			device({ id: 'd3', label: 'Old laptop', revoked_at: '2026-08-02T00:00:00Z' }),
			device({ id: 'd4', label: 'Old Android', revoked_at: '2026-08-03T00:00:00Z' })
		]);

		mount(PersonPage);

		expect(await screen.findByTestId('device-previous-disclose')).toHaveTextContent(
			'Signed out before (3)'
		);
		expect(screen.getAllByTestId('device-previous-row')).toHaveLength(3);
	});

	it('names each signed-out device by its label inside the disclosure', async () => {
		vi.mocked(listDevices).mockResolvedValue([
			device({ id: 'd1', label: 'Grandma’s old iPad', revoked_at: '2026-08-01T00:00:00Z' }),
			device({ id: 'd2', label: 'Lost laptop', revoked_at: '2026-08-02T00:00:00Z' })
		]);

		mount(PersonPage);

		const rows = await screen.findAllByTestId('device-previous-row');
		expect(rows[0]).toHaveTextContent('Grandma’s old iPad');
		expect(rows[1]).toHaveTextContent('Lost laptop');
		// Both rows say why they're there, not just their name.
		expect(rows[0]).toHaveTextContent(strings.admin.deviceRevoked);
		expect(rows[1]).toHaveTextContent(strings.admin.deviceRevoked);
	});

	it('keeps the server order within each list even when live and revoked rows are interleaved', async () => {
		vi.mocked(listDevices).mockResolvedValue([
			device({ id: 'd1', label: 'Newest revoked', revoked_at: '2026-08-03T00:00:00Z' }),
			device({ id: 'd2', label: 'Newest live', revoked_at: null }),
			device({ id: 'd3', label: 'Older revoked', revoked_at: '2026-08-01T00:00:00Z' }),
			device({ id: 'd4', label: 'Older live', revoked_at: null })
		]);

		mount(PersonPage);

		const nameInputs = await screen.findAllByTestId<HTMLInputElement>('device-name');
		expect(nameInputs.map((input) => input.value)).toEqual(['Newest live', 'Older live']);
		const previousRows = screen.getAllByTestId('device-previous-row');
		expect(previousRows[0]).toHaveTextContent('Newest revoked');
		expect(previousRows[1]).toHaveTextContent('Older revoked');
	});

	it('an in-flight rename edit vanishes cleanly, with no crash, when the device is revoked out from under it', async () => {
		// Named as an open risk in the phase 1 handoff: `deviceNames` is keyed off the full
		// `devices` array and `reseedRecord` only reseeds unedited rows, but the live list now
		// renders a *subset* of `devices`. If a Steward is mid-edit on a device that another
		// session revokes before they save, the row moves out of the editable list entirely on
		// the next refresh — this pins that the page does not crash, does not leave a ghost
		// input for the now-revoked device, and shows the revoked row using the server's label
		// rather than the Steward's unsaved typed text.
		vi.mocked(listDevices)
			.mockResolvedValueOnce([
				device({ id: 'd1', label: 'iPhone', revoked_at: null }),
				device({ id: 'd2', label: 'iPad', revoked_at: null })
			])
			// Someone else revoked d1 between the first load and the refresh triggered below;
			// d2 is now revoked too, as a direct result of the click below.
			.mockResolvedValueOnce([
				device({ id: 'd1', label: 'iPhone', revoked_at: '2026-08-05T00:00:00Z' }),
				device({ id: 'd2', label: 'iPad', revoked_at: '2026-08-05T00:00:01Z' })
			]);
		vi.mocked(revokeDevice).mockResolvedValue(
			device({ id: 'd2', label: 'iPad', is_current: false })
		);

		mount(PersonPage);
		const nameInputs = await screen.findAllByTestId<HTMLInputElement>('device-name');
		expect(nameInputs).toHaveLength(2);

		// Steward starts typing a new label for d1 but never saves it.
		await fireEvent.input(nameInputs[0], { target: { value: 'Unsaved edit' } });

		// Revoking d2 triggers refresh(), which is when d1's revocation (from elsewhere) is
		// first observed by this page.
		const revokeButtons = await screen.findAllByTestId<HTMLButtonElement>('device-revoke');
		await fireEvent.click(revokeButtons[1]);

		await expect.poll(() => screen.queryAllByTestId('device-row')).toHaveLength(0);
		expect(screen.queryByTestId('device-name')).not.toBeInTheDocument();
		const previousRows = screen.getAllByTestId('device-previous-row');
		expect(previousRows).toHaveLength(2);
		// The revoked row shows what the server actually has, not the Steward's abandoned typed
		// text — there is no control left through which "Unsaved edit" could ever be sent.
		expect(screen.queryByText('Unsaved edit')).not.toBeInTheDocument();
		expect(previousRows.some((row) => row.textContent?.includes('iPhone'))).toBe(true);
	});
});
