import { fireEvent, render as mount, screen, waitFor } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import LoginPage from '../routes/login/+page.svelte';
import { goto } from '$app/navigation';
import { ApiError } from '#lib/api/client.ts';
import { login } from '#lib/api/auth.ts';
import { listJournals } from '#lib/api/journals.ts';
import { authState } from '#lib/boot/authState.svelte.ts';
import { adoptIdentity, rememberAuth } from '#lib/sync/session.ts';
import { strings } from '#lib/strings.ts';

/**
 * `login/+page.svelte`'s `submit` handler is the one login path with no test coverage at all
 * before this file — `admin/personPage/` and friends cover everything downstream of a
 * signed-in session, but nothing exercised the handler itself. Phase 2's handoff singled out
 * two risks here: (1) an ordinary Steward with no journals must still land on `/admin` through
 * the new `decideLandingRoute` call, and (2) a network failure on the *new* `listJournals()`
 * call — added after `login()` and `adoptIdentity()` already succeeded — must "surface sensibly
 * rather than stranding the Steward mid-login". The tests below show it does not: `submit`
 * wraps `login()`, `adoptIdentity()`, and `listJournals()` in one try/catch, so a
 * `listJournals()` failure is indistinguishable from a `login()` failure to the catch block —
 * it paints a login-failure-shaped banner over a person who is, in fact, already signed in and
 * never navigates them anywhere.
 */

vi.mock('$app/navigation', () => ({ goto: vi.fn() }));
vi.mock('$app/paths', () => import('#lib/testing/appPaths.ts').then((m) => m.appPaths()));
vi.mock('#lib/api/auth.ts', () => ({ login: vi.fn() }));
vi.mock('#lib/api/journals.ts', () => ({ listJournals: vi.fn() }));
vi.mock('#lib/sync/db.ts', () => ({ db: {} }));
vi.mock('#lib/sync/session.ts', () => ({
	adoptIdentity: vi.fn(() => Promise.resolve(false)),
	rememberAuth: vi.fn(() => Promise.resolve())
}));

function steward(
	overrides: Partial<{ default_surface: 'admin' | 'journal' | 'feed' | null }> = {}
) {
	return {
		id: 'steward-1',
		display_name: 'Sam',
		is_steward: true,
		email: null,
		phone: null,
		default_surface: null,
		...overrides
	};
}

async function fillAndSubmit(name = 'Sam', password = 'correct-horse-battery'): Promise<void> {
	await fireEvent.input(screen.getByTestId('login-name'), { target: { value: name } });
	await fireEvent.input(screen.getByTestId('login-password'), { target: { value: password } });
	await fireEvent.click(screen.getByTestId('login-submit'));
}

beforeEach(() => {
	vi.mocked(login).mockReset();
	vi.mocked(listJournals).mockReset();
	vi.mocked(adoptIdentity).mockReset().mockResolvedValue(false);
	vi.mocked(goto).mockReset();
	vi.mocked(rememberAuth).mockClear();
	authState.set(null);
});

describe('login submit — the ordinary Steward path', () => {
	it('an ordinary Steward with no journals lands on /admin', async () => {
		vi.mocked(login).mockResolvedValue(steward());
		vi.mocked(listJournals).mockResolvedValue([]);

		mount(LoginPage);
		await fillAndSubmit();

		await waitFor(() => expect(goto).toHaveBeenCalledWith('/admin', { replaceState: true }));
		expect(adoptIdentity).toHaveBeenCalledWith({}, 'steward-1');
	});

	it(
		'publishes the fetched session to authState and rememberAuth — the gap this phase closes, ' +
			'since /admin never runs identity() and its header derives its switcher from authState alone',
		async () => {
			vi.mocked(login).mockResolvedValue(steward());
			vi.mocked(listJournals).mockResolvedValue([]);

			mount(LoginPage);
			await fillAndSubmit();

			await waitFor(() => expect(goto).toHaveBeenCalledWith('/admin', { replaceState: true }));
			expect(authState.current).toEqual({
				status: { setup_complete: true, signed_in: true },
				person_id: 'steward-1',
				journal_id: null,
				is_steward: true,
				display_name: 'Sam',
				has_grants: false,
				default_surface: null
			});
			expect(rememberAuth).toHaveBeenCalledWith({}, authState.current);
		}
	);

	it('a Steward whose default_surface points at their own journal lands there instead', async () => {
		vi.mocked(login).mockResolvedValue(steward({ default_surface: 'journal' }));
		vi.mocked(listJournals).mockResolvedValue([
			{
				id: 'j1',
				journaler_person_id: 'steward-1',
				title: "Sam's journal",
				journaler_display_name: 'Sam',
				default_audience_id: null,
				cadence: 'off',
				cadence_n: null,
				timezone: 'UTC',
				created_at: '2026-01-01T00:00:00Z'
			}
		]);

		mount(LoginPage);
		await fillAndSubmit();

		await waitFor(() => expect(goto).toHaveBeenCalledWith('/home', { replaceState: true }));
	});
});

describe('login submit — failure boundaries', () => {
	it('a 401 from login() shows the warm "name and password" copy and does not navigate', async () => {
		vi.mocked(login).mockRejectedValue(new ApiError(401, 'Unauthorized'));

		mount(LoginPage);
		await fillAndSubmit();

		expect(await screen.findByTestId('auth-error')).toHaveTextContent(strings.login.failed);
		expect(goto).not.toHaveBeenCalled();
		expect(adoptIdentity).not.toHaveBeenCalled();
	});

	it('a non-401 ApiError from login() shows the server-provided detail verbatim', async () => {
		vi.mocked(login).mockRejectedValue(new ApiError(500, 'Something backend-specific broke'));

		mount(LoginPage);
		await fillAndSubmit();

		expect(await screen.findByTestId('auth-error')).toHaveTextContent(
			'Something backend-specific broke'
		);
	});

	it('a non-ApiError thrown by login() falls back to the generic error copy', async () => {
		vi.mocked(login).mockRejectedValue(new TypeError('boom'));

		mount(LoginPage);
		await fillAndSubmit();

		expect(await screen.findByTestId('auth-error')).toHaveTextContent(strings.errors.generic);
	});

	it(
		'a listJournals() failure after a successful login still routes the person in, ' +
			'rather than stranding an already-authenticated person behind a login-failure banner',
		async () => {
			vi.mocked(login).mockResolvedValue(steward());
			// The offline-mapped ApiError request() throws for a dropped connection — status 0,
			// never 401 — so a naive catch would not even route this through the "wrong
			// password" copy; either way it must not show an error at all, since login and
			// adoptIdentity already succeeded.
			vi.mocked(listJournals).mockRejectedValue(new ApiError(0, strings.errors.offline));

			mount(LoginPage);
			await fillAndSubmit();

			expect(adoptIdentity).toHaveBeenCalledWith({}, 'steward-1');
			// /admin is the safe fallback when the surface can't be determined — the shell's own
			// guard re-validates from there.
			await waitFor(() => expect(goto).toHaveBeenCalledWith('/admin', { replaceState: true }));
			expect(screen.queryByTestId('auth-error')).not.toBeInTheDocument();
		}
	);

	it('clears a previous error banner on the next submit attempt', async () => {
		vi.mocked(login).mockRejectedValueOnce(new ApiError(401, 'Unauthorized'));

		mount(LoginPage);
		await fillAndSubmit();
		expect(await screen.findByTestId('auth-error')).toHaveTextContent(strings.login.failed);

		vi.mocked(login).mockResolvedValue(steward());
		vi.mocked(listJournals).mockResolvedValue([]);
		await fillAndSubmit();

		await waitFor(() => expect(screen.queryByTestId('auth-error')).not.toBeInTheDocument());
	});
});

describe('login submit — the working/disabled state', () => {
	it('disables the submit button while the request is in flight and re-enables it after', async () => {
		let resolveLogin!: (value: ReturnType<typeof steward>) => void;
		vi.mocked(login).mockReturnValue(
			new Promise((resolve) => {
				resolveLogin = resolve;
			})
		);

		mount(LoginPage);
		await fillAndSubmit();

		expect(screen.getByTestId('login-submit')).toBeDisabled();
		expect(screen.getByTestId('login-submit')).toHaveTextContent(strings.login.working);

		vi.mocked(listJournals).mockResolvedValue([]);
		resolveLogin(steward());

		await waitFor(() => expect(screen.getByTestId('login-submit')).not.toBeDisabled());
	});
});
