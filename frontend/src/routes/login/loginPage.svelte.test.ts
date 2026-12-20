import { fireEvent, render as mount, screen } from '@testing-library/svelte';
import { describe, expect, it, vi } from 'vitest';
import LoginPage from './+page.svelte';
import { login } from '#lib/api/auth.ts';
import { strings } from '#lib/strings.ts';

/**
 * This route had zero test coverage before the "Forgot your password?" link was added, and no
 * e2e spec exercises it either — these are just enough mocks to mount the page and check the
 * one new element, not a full test of the sign-in flow.
 */
vi.mock('$app/navigation', () => ({ goto: vi.fn() }));
vi.mock('$app/paths', () => import('#lib/testing/appPaths.ts').then((m) => m.appPaths()));
vi.mock('#lib/api/auth.ts', () => ({ login: vi.fn() }));
vi.mock('#lib/api/journals.ts', () => ({ listJournals: vi.fn() }));
vi.mock('#lib/session.ts', () => ({ decideLandingRoute: vi.fn(() => '/admin') }));
vi.mock('#lib/sync/db.ts', () => ({ db: {} }));
vi.mock('#lib/sync/session.ts', () => ({ adoptIdentity: vi.fn() }));

describe('the login page — inline errors', () => {
	it('blocks an empty password but applies no length rule', async () => {
		vi.mocked(login).mockReset().mockRejectedValue(new Error('offline'));
		mount(LoginPage);
		await fireEvent.input(screen.getByTestId('login-name'), { target: { value: 'Sam' } });

		await fireEvent.click(screen.getByTestId('login-submit'));

		await screen.findByTestId('login-password-error');
		expect(login).not.toHaveBeenCalled();

		await fireEvent.input(screen.getByTestId('login-password'), { target: { value: 'abc' } });
		await fireEvent.click(screen.getByTestId('login-submit'));

		await vi.waitFor(() => {
			expect(login).toHaveBeenCalledTimes(1);
		});
		expect(screen.queryByTestId('login-password-error')).toBeNull();
	});
});

describe('the login page — forgot-password link', () => {
	it('renders a link to /forgot-password with the right copy, outside the sign-in form', () => {
		mount(LoginPage);

		const link = screen.getByTestId('login-forgot-link');
		expect(link).toHaveAttribute('href', '/forgot-password');
		expect(link).toHaveTextContent(strings.login.forgotLink);

		// Not nested inside the sign-in <form> — an Enter keypress while filling in the password
		// field must submit the login form, not activate this link.
		const form = screen.getByTestId('login-submit').closest('form');
		expect(form?.contains(link)).toBe(false);
	});
});
