import { fireEvent, render as mount, screen } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import SettingsSheet from './SettingsSheet.svelte';
import { ApiError } from '$lib/api/client';
import { fetchMyPrefs, saveMyPrefs, type NotificationPrefs } from '$lib/api/prefs';
import { db } from '$lib/sync/db';
import { rememberAuth } from '$lib/sync/session';

vi.mock('$app/navigation', () => ({ goto: vi.fn() }));
vi.mock('$app/paths', () => ({ resolve: (path: string) => path }));
vi.mock('$lib/api/auth', () => ({ logout: vi.fn(), saveMyEmail: vi.fn() }));
vi.mock('$lib/api/prefs', () => ({ fetchMyPrefs: vi.fn(), saveMyPrefs: vi.fn() }));
vi.mock('$lib/sync/engine', () => ({
	engine: { syncNow: vi.fn(() => Promise.resolve()) }
}));
vi.mock('$lib/sync/mirror', () => ({ wipeMirror: vi.fn() }));

function prefs(overrides: Partial<NotificationPrefs> = {}): NotificationPrefs {
	return { email: null, nudge: false, digest: false, answered: false, ...overrides };
}

async function seedAuth(journalId: string | null): Promise<void> {
	await rememberAuth(db, {
		status: { setup_complete: true, signed_in: true },
		person_id: 'p1',
		journal_id: journalId,
		is_steward: false,
		display_name: 'Ruth',
		has_grants: true
	});
}

beforeEach(async () => {
	vi.clearAllMocks();
	await db.meta.clear();
	vi.mocked(fetchMyPrefs).mockResolvedValue(prefs());
	vi.mocked(saveMyPrefs).mockResolvedValue(prefs());
});

describe('the settings sheet — notification preferences', () => {
	it('loads prefs only once opened, not on mount', async () => {
		await seedAuth('j-1');

		mount(SettingsSheet, { props: { open: false, onclose: vi.fn() } });
		expect(fetchMyPrefs).not.toHaveBeenCalled();

		mount(SettingsSheet, { props: { open: true, onclose: vi.fn() } });
		await vi.waitFor(() => expect(fetchMyPrefs).toHaveBeenCalledTimes(1));
	});

	it('saves a toggle on change with no Save button', async () => {
		await seedAuth('j-1');
		vi.mocked(fetchMyPrefs).mockResolvedValue(prefs({ email: 'ruth@example.com' }));

		mount(SettingsSheet, { props: { open: true, onclose: vi.fn() } });
		const digest = await screen.findByTestId('settings-notify-digest');
		await fireEvent.click(digest);

		await vi.waitFor(() => expect(saveMyPrefs).toHaveBeenCalledTimes(1));
		expect(saveMyPrefs).toHaveBeenCalledWith({ digest: true });
		expect(screen.queryByRole('button', { name: /save/i })).not.toBeInTheDocument();
	});

	it('disables the toggles when there is no address', async () => {
		await seedAuth('j-1');
		vi.mocked(fetchMyPrefs).mockResolvedValue(prefs({ email: null }));

		mount(SettingsSheet, { props: { open: true, onclose: vi.fn() } });

		// `findByTestId` polls; `hasOwnJournal` resolves from a separate (fire-and-forget) local
		// read, so waiting on the nudge toggle specifically — not just the always-rendered
		// digest one — is what proves that read has landed before asserting against it.
		const nudge = await screen.findByTestId('settings-notify-nudge');
		expect(nudge).toBeDisabled();
		expect(screen.getByTestId('settings-notify-digest')).toBeDisabled();
		expect(screen.getByTestId('settings-notify-answered')).toBeDisabled();
		expect(screen.getByText(/Add an email above/)).toBeInTheDocument();
	});

	it('hides the nudge toggle for a Viewer with no journal of their own', async () => {
		await seedAuth(null);
		vi.mocked(fetchMyPrefs).mockResolvedValue(prefs({ email: 'ruth@example.com' }));

		mount(SettingsSheet, { props: { open: true, onclose: vi.fn() } });

		await screen.findByTestId('settings-notify-digest');
		expect(screen.queryByTestId('settings-notify-nudge')).not.toBeInTheDocument();
	});

	it('shows a quiet inline error, never a dialog', async () => {
		await seedAuth('j-1');
		vi.mocked(fetchMyPrefs).mockResolvedValue(prefs({ email: 'ruth@example.com' }));
		vi.mocked(saveMyPrefs).mockRejectedValue(new ApiError(500, 'boom'));

		mount(SettingsSheet, { props: { open: true, onclose: vi.fn() } });
		const digest = await screen.findByTestId('settings-notify-digest');
		await fireEvent.click(digest);

		const error = await screen.findByTestId('settings-notify-error');
		expect(error).toBeInTheDocument();
		expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
	});

	it('fires an independent PATCH per rapid click with no debounce — both requests reach the network', async () => {
		await seedAuth('j-1');
		vi.mocked(fetchMyPrefs).mockResolvedValue(prefs({ email: 'ruth@example.com' }));
		const resolvers: Array<(value: NotificationPrefs) => void> = [];
		vi.mocked(saveMyPrefs).mockImplementation(
			() =>
				new Promise((resolve) => {
					resolvers.push(resolve);
				})
		);

		mount(SettingsSheet, { props: { open: true, onclose: vi.fn() } });
		const digest = await screen.findByTestId('settings-notify-digest');
		// Two clicks before either PATCH resolves: checkbox toggles true then false.
		await fireEvent.click(digest);
		await fireEvent.click(digest);

		await vi.waitFor(() => expect(saveMyPrefs).toHaveBeenCalledTimes(2));
		expect(saveMyPrefs).toHaveBeenNthCalledWith(1, { digest: true });
		expect(saveMyPrefs).toHaveBeenNthCalledWith(2, { digest: false });

		resolvers.forEach((resolve) => resolve(prefs({ email: 'ruth@example.com' })));
	});

	it('a stale, late-rejecting PATCH from an earlier click can overwrite the error state after a later click already succeeded (race, pinned not fixed — each toggleNotify() call clears notifyError on entry, but nothing stops an out-of-order resolution from re-setting it after a newer call has already cleared and succeeded)', async () => {
		await seedAuth('j-1');
		vi.mocked(fetchMyPrefs).mockResolvedValue(prefs({ email: 'ruth@example.com' }));
		let rejectFirst: (reason: unknown) => void = () => {};
		vi.mocked(saveMyPrefs)
			.mockImplementationOnce(
				() =>
					new Promise((_resolve, reject) => {
						rejectFirst = reject;
					})
			)
			.mockResolvedValueOnce(prefs({ email: 'ruth@example.com', digest: false }));

		mount(SettingsSheet, { props: { open: true, onclose: vi.fn() } });
		const digest = await screen.findByTestId('settings-notify-digest');
		await fireEvent.click(digest); // PATCH {digest:true} — left pending
		await fireEvent.click(digest); // PATCH {digest:false} — resolves immediately

		await vi.waitFor(() => expect(saveMyPrefs).toHaveBeenCalledTimes(2));
		// The later, already-completed action succeeded — no error should be showing yet.
		expect(screen.queryByTestId('settings-notify-error')).not.toBeInTheDocument();

		// The stale first call finally rejects, well after the newer one already won.
		rejectFirst(new ApiError(500, 'boom'));
		const error = await screen.findByTestId('settings-notify-error');
		expect(error).toBeInTheDocument();
	});
});
