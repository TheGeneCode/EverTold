import { fireEvent, render as mount, screen } from '@testing-library/svelte';
import { createRawSnippet } from 'svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import AdminLayout from '../../routes/admin/+layout.svelte';
import { goto } from '$app/navigation';
import { logout } from '#lib/api/auth.ts';
import { authState } from '#lib/boot/authState.svelte.ts';
import { db } from '#lib/sync/db.ts';
import { rememberAuth, type CachedAuth } from '#lib/sync/session.ts';
import { strings } from '#lib/strings.ts';

const children = createRawSnippet(() => ({ render: () => '<p>screen</p>' }));

/**
 * The admin shell had no test file before this phase — it was the one shell with no way out
 * (`ShellSwitch`'s whole reason for existing). Unlike the Journaler and Viewer layouts, this one
 * has no onMount IIFE that seeds `authState` from Dexie itself, so — outside the one Dexie-only
 * case below, which exercises `guardShell`'s own network fallback — each case seeds both the
 * Dexie cache (`guardShell`) and `authState` (`ShellSwitch`) directly.
 */

vi.mock('$app/paths', () => import('#lib/testing/appPaths.ts').then((m) => m.appPaths()));
vi.mock('$app/navigation', () => ({ goto: vi.fn() }));
vi.mock('#lib/api/auth.ts', () => ({
	logout: vi.fn(),
	fetchMe: vi.fn(() =>
		Promise.resolve({
			id: 'steward-1',
			display_name: 'Sam',
			is_steward: true,
			email: null,
			phone: null
		})
	)
}));
vi.mock('#lib/api/journals.ts', () => ({ listJournals: vi.fn(() => Promise.resolve([])) }));

const STEWARD = 'steward-1';

async function seedAdmin(overrides: Partial<CachedAuth> = {}): Promise<void> {
	const auth: CachedAuth = {
		status: { setup_complete: true, signed_in: true },
		person_id: STEWARD,
		journal_id: null,
		is_steward: true,
		display_name: 'Sam',
		has_grants: false,
		default_surface: null,
		...overrides
	};
	await rememberAuth(db, auth);
	authState.set(auth);
}

describe('the admin shell', () => {
	beforeEach(async () => {
		vi.clearAllMocks();
		await db.meta.clear();
		authState.set(null);
	});

	it('offers the journal and the feed', async () => {
		await seedAdmin({ journal_id: 'j1', has_grants: true });

		mount(AdminLayout, { props: { children } });

		expect(await screen.findByTestId('shell-switch-journal')).toHaveAttribute('href', '/home');
		expect(screen.getByTestId('shell-switch-feed')).toHaveAttribute('href', '/feed');
	});

	it('shows no switcher for a Steward who only administers', async () => {
		await seedAdmin({ journal_id: null, has_grants: false });

		mount(AdminLayout, { props: { children } });

		await screen.findByTestId('nav-backups');
		expect(screen.queryByTestId('shell-switch-journal')).toBeNull();
		expect(screen.queryByTestId('shell-switch-feed')).toBeNull();
	});

	it('never offers itself', async () => {
		await seedAdmin({ journal_id: 'j1', has_grants: true });

		mount(AdminLayout, { props: { children } });

		await screen.findByTestId('shell-switch-journal');
		expect(screen.queryByTestId('shell-switch-admin')).toBeNull();
	});

	it('renders its own nav with no session facts, and does not throw', async () => {
		// Neither Dexie nor `authState` has anything — `guardShell` falls back to its own network
		// fetch (mocked above to answer as a Steward), while `ShellSwitch` reads only `authState`
		// and must render nothing rather than throw on a null session.
		mount(AdminLayout, { props: { children } });

		expect(await screen.findByTestId('nav-backups')).toBeInTheDocument();
		expect(screen.queryByTestId('shell-switch-journal')).toBeNull();
		expect(screen.queryByTestId('shell-switch-feed')).toBeNull();
		expect(screen.queryByTestId('shell-switch-admin')).toBeNull();
	});

	it('signing out is busy and runs once, then recovers when the server call fails', async () => {
		let reject: (reason: Error) => void = () => {};
		vi.mocked(logout).mockReturnValueOnce(
			new Promise((_, fail) => {
				reject = fail;
			})
		);
		await seedAdmin();
		mount(AdminLayout, { props: { children } });
		const button = await screen.findByTestId('admin-sign-out');

		await fireEvent.click(button);
		await fireEvent.click(button);

		expect(logout).toHaveBeenCalledTimes(1);
		expect(button).toBeDisabled();
		expect(button).toHaveAttribute('data-busy');
		expect(button).toHaveTextContent(strings.busy.signingOut);

		reject(new Error('already signed out'));

		await vi.waitFor(() => expect(button).toBeEnabled());
		expect(button).not.toHaveAttribute('data-busy');
		expect(goto).toHaveBeenCalledWith('/login', { replaceState: true });
	});
});
