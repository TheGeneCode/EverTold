import { fireEvent, render as mount, screen } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import SettingsSheet from './SettingsSheet.svelte';
import { goto } from '$app/navigation';
import { logout, saveMyEmail } from '#lib/api/auth.ts';
import { ApiError } from '#lib/api/client.ts';
import { fetchMyPrefs, saveMyPrefs, type NotificationPrefs } from '#lib/api/prefs.ts';
import { db } from '#lib/sync/db.ts';
import { rememberAuth } from '#lib/sync/session.ts';
import { strings } from '#lib/strings.ts';

vi.mock('$app/navigation', () => ({ goto: vi.fn() }));
vi.mock('$app/paths', () => import('#lib/testing/appPaths.ts').then((m) => m.appPaths()));
vi.mock('#lib/api/auth.ts', () => ({ logout: vi.fn(), saveMyEmail: vi.fn() }));
vi.mock('#lib/api/prefs.ts', () => ({ fetchMyPrefs: vi.fn(), saveMyPrefs: vi.fn() }));
vi.mock('#lib/sync/engine.ts', () => ({
	engine: { syncNow: vi.fn(() => Promise.resolve()) }
}));
vi.mock('#lib/sync/mirror.ts', () => ({ wipeMirror: vi.fn() }));

function prefs(overrides: Partial<NotificationPrefs> = {}): NotificationPrefs {
	return { email: null, nudge: false, digest: false, answered: false, asked: false, ...overrides };
}

async function seedAuth(journalId: string | null, isSteward = false): Promise<void> {
	await rememberAuth(db, {
		status: { setup_complete: true, signed_in: true },
		person_id: 'p1',
		journal_id: journalId,
		is_steward: isSteward,
		display_name: 'Ruth',
		has_grants: true,
		default_surface: null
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
		expect(screen.getByTestId('settings-notify-asked')).toBeDisabled();
		expect(screen.getByText(/Add an email above/)).toBeInTheDocument();
	});

	it("hides the nudge and asked toggles for a Viewer with no journal of their own — `_asked_context` only ever fires for a journal's own writer, so the toggle would do nothing", async () => {
		await seedAuth(null);
		vi.mocked(fetchMyPrefs).mockResolvedValue(prefs({ email: 'ruth@example.com' }));

		mount(SettingsSheet, { props: { open: true, onclose: vi.fn() } });

		await screen.findByTestId('settings-notify-digest');
		expect(screen.queryByTestId('settings-notify-nudge')).not.toBeInTheDocument();
		expect(screen.queryByTestId('settings-notify-asked')).not.toBeInTheDocument();
	});

	it('links About Evertold for a pure Viewer with no journal — the AGPL source offer reaches every role', async () => {
		await seedAuth(null);
		vi.mocked(fetchMyPrefs).mockResolvedValue(prefs({ email: 'ruth@example.com' }));

		mount(SettingsSheet, { props: { open: true, onclose: vi.fn() } });

		const link = await screen.findByTestId('settings-about-evertold-link');
		expect(link).toHaveAttribute('href', '/about-evertold');
	});

	it('settings sheet toggles the asked preference', async () => {
		await seedAuth('j-1');
		vi.mocked(fetchMyPrefs).mockResolvedValue(prefs({ email: 'ruth@example.com', asked: true }));

		mount(SettingsSheet, { props: { open: true, onclose: vi.fn() } });
		const asked = await screen.findByTestId('settings-notify-asked');
		expect(asked).toBeChecked();
		await fireEvent.click(asked);

		await vi.waitFor(() => expect(saveMyPrefs).toHaveBeenCalledTimes(1));
		expect(saveMyPrefs).toHaveBeenCalledWith({ asked: false });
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

describe('the settings sheet — sign out', () => {
	it('hides the control from a non-Steward — they have no password to sign back in with, and /login is the one screen UX-PRINCIPLES §15 forbids showing them', async () => {
		await seedAuth('j-1', false);
		vi.mocked(fetchMyPrefs).mockResolvedValue(prefs({ email: 'ruth@example.com' }));

		mount(SettingsSheet, { props: { open: true, onclose: vi.fn() } });

		// `findByTestId` polls a control known to render regardless of role, so the
		// (async) isSteward read has landed before asserting sign-out stayed absent.
		await screen.findByTestId('settings-notify-digest');
		expect(screen.queryByTestId('settings-sign-out')).not.toBeInTheDocument();
	});

	it('offers the control to a Steward and sends them to the password screen they do have', async () => {
		await seedAuth('j-1', true);
		vi.mocked(fetchMyPrefs).mockResolvedValue(prefs({ email: 'ruth@example.com' }));

		mount(SettingsSheet, { props: { open: true, onclose: vi.fn() } });
		const signOut = await screen.findByTestId('settings-sign-out');
		await fireEvent.click(signOut);

		await vi.waitFor(() => expect(goto).toHaveBeenCalledWith('/login', { replaceState: true }));
	});

	it('defaults to hidden the instant the sheet opens, before the cached-auth read has resolved — fails closed, never open', async () => {
		// Steward this time: if the control rendered from anything other than a resolved,
		// checked answer, this is the seed that would prove it by showing up too early.
		await seedAuth('j-1', true);
		vi.mocked(fetchMyPrefs).mockResolvedValue(prefs({ email: 'ruth@example.com' }));

		mount(SettingsSheet, { props: { open: true, onclose: vi.fn() } });

		// Asserted synchronously, with no await: `isSteward` starts `$state(false)` and only
		// flips once `readAuth(db)` — a microtask — resolves. A gate that rendered from a
		// stale or default *true* would be caught here, before that microtask has had a
		// chance to run.
		expect(screen.queryByTestId('settings-sign-out')).not.toBeInTheDocument();

		// Let the pending work settle so it doesn't leak into the next test.
		await screen.findByTestId('settings-sign-out');
	});

	it('hides the control when there is no cached session at all — a signed-out render, or one from before is_steward existed', async () => {
		// No seedAuth(): db.meta is empty (cleared in beforeEach), so readAuth(db) resolves
		// null and `auth?.is_steward ?? false` must fail closed rather than throw or default open.
		vi.mocked(fetchMyPrefs).mockResolvedValue(prefs({ email: 'ruth@example.com' }));

		mount(SettingsSheet, { props: { open: true, onclose: vi.fn() } });

		await screen.findByTestId('settings-notify-digest');
		expect(screen.queryByTestId('settings-sign-out')).not.toBeInTheDocument();
	});

	it('re-reads isSteward on every open rather than caching the first answer — a stale verdict must not survive a close/reopen after the cached session changed underneath it', async () => {
		await seedAuth('j-1', true);
		vi.mocked(fetchMyPrefs).mockResolvedValue(prefs({ email: 'ruth@example.com' }));

		const { rerender } = mount(SettingsSheet, { props: { open: true, onclose: vi.fn() } });
		await screen.findByTestId('settings-sign-out');

		await rerender({ open: false, onclose: vi.fn() });
		// Same device, same person id, but no longer a Steward by the time it is reopened —
		// stands in for whatever produced the earlier cached row no longer holding, without
		// depending on a same-mounted-instance identity handoff the app's own navigation
		// cannot currently produce.
		await seedAuth('j-1', false);
		await rerender({ open: true, onclose: vi.fn() });

		// `settings-notify-digest` is unconditional and already in the DOM from the first
		// open — reopening never removes it — so waiting on it proves nothing about whether
		// the reopen's own `readAuth(db)` has resolved yet. Polling the sign-out control
		// itself is what actually waits for that.
		await vi.waitFor(() =>
			expect(screen.queryByTestId('settings-sign-out')).not.toBeInTheDocument()
		);
	});
});

describe('the settings sheet — Steward email change needs a password', () => {
	it('does not autosave a Steward email edit; shows a password box and saves with it', async () => {
		await seedAuth('j-1', true);
		vi.mocked(fetchMyPrefs).mockResolvedValue(prefs({ email: 'ruth@example.com' }));
		vi.mocked(saveMyEmail).mockResolvedValue({} as never);

		mount(SettingsSheet, { props: { open: true, onclose: vi.fn() } });
		await screen.findByTestId('settings-sign-out');
		const email = screen.getByTestId('settings-email');
		expect(screen.queryByTestId('settings-email-password')).not.toBeInTheDocument();

		await fireEvent.input(email, { target: { value: 'new@example.com' } });
		await fireEvent.change(email);
		expect(saveMyEmail).not.toHaveBeenCalled();

		await fireEvent.input(await screen.findByTestId('settings-email-password'), {
			target: { value: 'hunter2-hunter2' }
		});
		await fireEvent.click(screen.getByTestId('settings-email-save'));

		await vi.waitFor(() =>
			expect(saveMyEmail).toHaveBeenCalledWith('new@example.com', 'hunter2-hunter2')
		);
		await vi.waitFor(() =>
			expect(screen.queryByTestId('settings-email-password')).not.toBeInTheDocument()
		);
	});

	it('keeps autosaving a non-Steward email edit with no password box', async () => {
		await seedAuth('j-1', false);
		vi.mocked(fetchMyPrefs).mockResolvedValue(prefs({ email: 'ruth@example.com' }));
		vi.mocked(saveMyEmail).mockResolvedValue({} as never);

		mount(SettingsSheet, { props: { open: true, onclose: vi.fn() } });
		const email = await screen.findByTestId('settings-email');
		await fireEvent.input(email, { target: { value: 'new@example.com' } });
		await fireEvent.change(email);

		await vi.waitFor(() => expect(saveMyEmail).toHaveBeenCalledTimes(1));
		expect(screen.queryByTestId('settings-email-password')).not.toBeInTheDocument();
	});
});

describe('the settings sheet — busy states', () => {
	it('sign out says so and runs once', async () => {
		await seedAuth('j-1', true);
		let release!: () => void;
		const held = new Promise<void>((resolve) => (release = resolve));
		vi.mocked(logout).mockReturnValue(held as ReturnType<typeof logout>);
		mount(SettingsSheet, { props: { open: true, onclose: vi.fn() } });
		const signOut = await screen.findByTestId('settings-sign-out');

		await fireEvent.click(signOut);
		await fireEvent.click(signOut);

		expect(logout).toHaveBeenCalledTimes(1);
		expect(signOut).toHaveTextContent(strings.busy.signingOut);
		expect(signOut).toHaveAttribute('data-busy');

		release();
		await vi.waitFor(() => expect(goto).toHaveBeenCalledTimes(1));
	});
});

describe('the settings sheet — busy email save', () => {
	it('locks the button while saving and frees it after a refusal', async () => {
		await seedAuth('j-1', true);
		vi.mocked(fetchMyPrefs).mockResolvedValue(prefs({ email: 'ruth@example.com' }));
		let fail!: (reason: Error) => void;
		vi.mocked(saveMyEmail).mockReturnValue(new Promise((_, reject) => (fail = reject)));
		mount(SettingsSheet, { props: { open: true, onclose: vi.fn() } });
		await screen.findByTestId('settings-sign-out');
		const email = screen.getByTestId('settings-email');
		await fireEvent.input(email, { target: { value: 'new@example.com' } });
		const save = await screen.findByTestId('settings-email-save');

		await fireEvent.click(save);

		expect(save).toBeDisabled();
		expect(save).toHaveAttribute('data-busy');
		expect(save).toHaveTextContent(strings.busy.saving);

		fail(new ApiError(403, 'Wrong password.'));
		await vi.waitFor(() => expect(save).toBeEnabled());
		expect(save).not.toHaveAttribute('data-busy');
		expect(save).toHaveTextContent(strings.settings.emailSave);
	});
});
