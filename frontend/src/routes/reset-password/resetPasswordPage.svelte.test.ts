import { fireEvent, render as mount, screen } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import ResetPasswordPage from './+page.svelte';
import { goto } from '$app/navigation';
import { ApiError } from '#lib/api/client.ts';
import { resetPassword } from '#lib/api/auth.ts';
import { adoptIdentity } from '#lib/sync/session.ts';
import { strings } from '#lib/strings.ts';

vi.mock('$app/navigation', () => ({ goto: vi.fn() }));
vi.mock('$app/paths', () => import('#lib/testing/appPaths.ts').then((m) => m.appPaths()));
vi.mock('#lib/api/auth.ts', () => ({ resetPassword: vi.fn() }));
vi.mock('#lib/sync/session.ts', () => ({ adoptIdentity: vi.fn() }));
vi.mock('#lib/sync/db.ts', () => ({ db: {} }));

function personResult(overrides: Record<string, unknown> = {}) {
	return {
		id: 'p1',
		display_name: 'Sam',
		is_steward: true,
		email: null,
		phone: null,
		default_surface: null,
		...overrides
	};
}

beforeEach(() => {
	vi.mocked(resetPassword).mockReset();
	vi.mocked(adoptIdentity).mockReset().mockResolvedValue(true);
	vi.mocked(goto).mockReset().mockResolvedValue(undefined);
	window.location.hash = '';
});

describe('the reset-password page — missing token', () => {
	it('shows the missing-token state with no hash at all', async () => {
		window.location.hash = '';

		mount(ResetPasswordPage);

		const unusable = await screen.findByTestId('reset-unusable');
		expect(unusable).toHaveTextContent(strings.resetPassword.missingToken);
		expect(window.location.hash).toBe('');
	});
});

describe('the reset-password page — token handling', () => {
	it('strips the hash from the URL immediately, even before resetPassword resolves', async () => {
		window.location.hash = '#abc123';
		vi.mocked(resetPassword).mockReturnValue(new Promise(() => {})); // never resolves

		mount(ResetPasswordPage);

		expect(location.hash).toBe('');
	});
});

describe('the reset-password page — successful reset', () => {
	it('successful submit calls adoptIdentity and goto(/admin)', async () => {
		window.location.hash = '#abc123';
		vi.mocked(resetPassword).mockResolvedValue(personResult({ id: 'p1' }));
		vi.mocked(adoptIdentity).mockResolvedValue(true);

		mount(ResetPasswordPage);

		const passwordInput = await screen.findByTestId('reset-password');
		const submit = screen.getByTestId('reset-submit');

		await fireEvent.input(passwordInput, { target: { value: 'correct-horse-battery' } });
		await fireEvent.click(submit);

		await vi.waitFor(() => {
			expect(adoptIdentity).toHaveBeenCalledWith({}, 'p1');
		});

		expect(goto).toHaveBeenCalledWith('/admin', { replaceState: true });
	});
});

describe('the reset-password page — errors', () => {
	it('a 400 ApiError shows the unusable state', async () => {
		window.location.hash = '#abc123';
		vi.mocked(resetPassword).mockRejectedValue(new ApiError(400, 'unusable'));

		mount(ResetPasswordPage);

		const passwordInput = await screen.findByTestId('reset-password');
		const submit = screen.getByTestId('reset-submit');

		await fireEvent.input(passwordInput, { target: { value: 'correct-horse-battery' } });
		await fireEvent.click(submit);

		const unusable = await screen.findByTestId('reset-unusable');
		expect(unusable).toHaveTextContent(strings.resetPassword.unusableTitle);
		expect(document.body.textContent).toContain(strings.resetPassword.unusableBody);
		expect(screen.queryByTestId('reset-password')).not.toBeInTheDocument();
	});

	it('a non-400 error shows the form with generic error message', async () => {
		window.location.hash = '#abc123';
		vi.mocked(resetPassword).mockRejectedValue(new Error('offline'));

		mount(ResetPasswordPage);

		const passwordInput = await screen.findByTestId('reset-password');
		const submit = screen.getByTestId('reset-submit');

		await fireEvent.input(passwordInput, { target: { value: 'correct-horse-battery' } });
		await fireEvent.click(submit);

		const error = await screen.findByTestId('reset-error');
		expect(error).toHaveTextContent(strings.errors.generic);
		expect(screen.getByTestId('reset-password')).toBeInTheDocument();
	});

	it('an ApiError with a non-400 status shows the form with generic error message', async () => {
		window.location.hash = '#abc123';
		vi.mocked(resetPassword).mockRejectedValue(new ApiError(500, 'server error'));

		mount(ResetPasswordPage);

		const passwordInput = await screen.findByTestId('reset-password');
		const submit = screen.getByTestId('reset-submit');

		await fireEvent.input(passwordInput, { target: { value: 'correct-horse-battery' } });
		await fireEvent.click(submit);

		const error = await screen.findByTestId('reset-error');
		expect(error).toHaveTextContent(strings.errors.generic);
		expect(screen.getByTestId('reset-password')).toBeInTheDocument();
	});
});

describe('the reset-password page — length feedback', () => {
	it('a short password never reaches the server and focus lands on the field', async () => {
		window.location.hash = '#abc123';
		mount(ResetPasswordPage);

		const passwordInput = await screen.findByTestId('reset-password');
		await fireEvent.input(passwordInput, { target: { value: 'short' } });
		await fireEvent.click(screen.getByTestId('reset-submit'));

		const error = await screen.findByTestId('reset-password-error');
		expect(error).toHaveTextContent(strings.formErrors.passwordTooShort(5, 12));
		expect(resetPassword).not.toHaveBeenCalled();
		await vi.waitFor(() => {
			expect(document.activeElement).toBe(passwordInput);
		});
	});

	it('a 422 shows the length message, not the generic one, and keeps the form', async () => {
		window.location.hash = '#abc123';
		vi.mocked(resetPassword).mockRejectedValue(new ApiError(422, 'x'));
		mount(ResetPasswordPage);

		const passwordInput = await screen.findByTestId('reset-password');
		await fireEvent.input(passwordInput, { target: { value: 'correct-horse-battery' } });
		await fireEvent.click(screen.getByTestId('reset-submit'));

		const error = await screen.findByTestId('reset-error');
		expect(error).toHaveTextContent(strings.formErrors.passwordTooShort(21, 12));
		expect(screen.getByTestId('reset-password')).toBeInTheDocument();
	});
});

describe('the reset-password page — the "done" phase while goto is in flight', () => {
	it('shows a loading state, not a blank screen, while goto(/admin) is pending', async () => {
		window.location.hash = '#abc123';
		vi.mocked(resetPassword).mockResolvedValue(personResult({ id: 'p1' }));
		vi.mocked(adoptIdentity).mockResolvedValue(true);
		// Never resolves — stands in for a slow client-side navigation.
		vi.mocked(goto).mockReturnValue(new Promise(() => {}));

		mount(ResetPasswordPage);

		const passwordInput = await screen.findByTestId('reset-password');
		const submit = screen.getByTestId('reset-submit');

		await fireEvent.input(passwordInput, { target: { value: 'correct-horse-battery' } });
		await fireEvent.click(submit);

		await vi.waitFor(() => {
			expect(adoptIdentity).toHaveBeenCalledWith({}, 'p1');
		});

		// `phase` is 'done', which shares the loading render with 'working' — the redirect is
		// in flight, so a loading message beats a blank screen.
		expect(await screen.findByTestId('reset-working')).toHaveTextContent(strings.errors.loading);
		expect(screen.queryByTestId('reset-password')).not.toBeInTheDocument();
	});

	it('falls back to the form with a generic error if goto(/admin) rejects after a successful reset', async () => {
		window.location.hash = '#abc123';
		vi.mocked(resetPassword).mockResolvedValue(personResult({ id: 'p1' }));
		vi.mocked(adoptIdentity).mockResolvedValue(true);
		vi.mocked(goto).mockRejectedValue(new Error('navigation failed'));

		mount(ResetPasswordPage);

		const passwordInput = await screen.findByTestId('reset-password');
		const submit = screen.getByTestId('reset-submit');

		await fireEvent.input(passwordInput, { target: { value: 'correct-horse-battery' } });
		await fireEvent.click(submit);

		// The rejected goto is caught by the same try/catch as resetPassword, which resets
		// `phase` back to 'form' so the error actually renders and the form is usable again —
		// the password has already changed server-side, so getting stuck here would be worse
		// than a plain retry.
		const error = await screen.findByTestId('reset-error');
		expect(error).toHaveTextContent(strings.errors.generic);
		expect(screen.getByTestId('reset-password')).toBeInTheDocument();
	});
});

describe('the reset-password page — the password hint', () => {
	it('renders strings.resetPassword.passwordHint on the form', async () => {
		window.location.hash = '#abc123';

		mount(ResetPasswordPage);

		await screen.findByTestId('reset-password');
		expect(screen.getByText(strings.resetPassword.passwordHint)).toBeInTheDocument();
	});
});

describe('the reset-password page — token replay after consumption', () => {
	it('a reload after the token has already been stripped from the URL shows missing, not a stale form', async () => {
		window.location.hash = '#abc123';
		const first = mount(ResetPasswordPage);

		await screen.findByTestId('reset-password');
		expect(window.location.hash).toBe('');
		first.unmount();

		// Simulates a page reload / back-navigation landing on this route again: a fresh mount
		// of the same component, with the hash already gone because `replaceState` consumed it
		// on the previous mount.
		mount(ResetPasswordPage);

		const unusable = await screen.findByTestId('reset-unusable');
		expect(unusable).toHaveTextContent(strings.resetPassword.missingToken);
	});
});

describe('the reset-password page — repeated submit', () => {
	it('a second click while the first submit is still in flight does not call resetPassword twice', async () => {
		window.location.hash = '#abc123';
		let resolveCall: (person: ReturnType<typeof personResult>) => void = () => {};
		vi.mocked(resetPassword).mockReturnValue(
			new Promise((resolve) => {
				resolveCall = resolve;
			})
		);

		mount(ResetPasswordPage);

		const passwordInput = await screen.findByTestId('reset-password');
		const submit = screen.getByTestId('reset-submit') as HTMLButtonElement;

		await fireEvent.input(passwordInput, { target: { value: 'correct-horse-battery' } });
		await fireEvent.click(submit);

		expect(submit).toBeDisabled();

		// A second click while disabled and mid-flight — the button's `disabled` attribute is
		// the only thing standing between one submit and two.
		await fireEvent.click(submit);

		expect(resetPassword).toHaveBeenCalledTimes(1);

		resolveCall(personResult());
	});
});
