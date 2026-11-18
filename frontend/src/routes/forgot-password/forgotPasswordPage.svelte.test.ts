import { fireEvent, render as mount, screen } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import ForgotPasswordPage from './+page.svelte';
import { forgotPassword } from '#lib/api/auth.ts';
import { strings } from '#lib/strings.ts';

vi.mock('$app/paths', () => import('#lib/testing/appPaths.ts').then((m) => m.appPaths()));
vi.mock('#lib/api/auth.ts', () => ({ forgotPassword: vi.fn() }));

beforeEach(() => {
	vi.mocked(forgotPassword).mockReset();
});

describe('the forgot-password page', () => {
	it('submitting shows the confirmation, not the form', async () => {
		vi.mocked(forgotPassword).mockResolvedValue(undefined);

		mount(ForgotPasswordPage);

		const input = await screen.findByTestId('forgot-name');
		const submit = screen.getByTestId('forgot-submit');

		await fireEvent.change(input, { target: { value: 'Sam' } });
		await fireEvent.click(submit);

		expect(screen.getByTestId('forgot-confirmation')).toBeInTheDocument();
		expect(screen.queryByTestId('forgot-name')).not.toBeInTheDocument();
	});

	it('a rejected forgotPassword call still shows the same confirmation heading', async () => {
		vi.mocked(forgotPassword).mockRejectedValue(new Error('offline'));

		mount(ForgotPasswordPage);

		const input = await screen.findByTestId('forgot-name');
		const submit = screen.getByTestId('forgot-submit');

		await fireEvent.change(input, { target: { value: 'Sam' } });
		await fireEvent.click(submit);

		expect(screen.getByTestId('forgot-confirmation')).toHaveTextContent(
			strings.forgotPassword.confirmationTitle
		);
		expect(screen.queryByTestId('forgot-name')).not.toBeInTheDocument();
	});

	it('the no-email fallback note is present before and after submit', async () => {
		vi.mocked(forgotPassword).mockResolvedValue(undefined);

		mount(ForgotPasswordPage);

		expect(screen.getByText(strings.forgotPassword.noEmailTitle)).toBeInTheDocument();
		expect(screen.getByText(strings.forgotPassword.noEmailBody)).toBeInTheDocument();

		const input = await screen.findByTestId('forgot-name');
		const submit = screen.getByTestId('forgot-submit');

		await fireEvent.change(input, { target: { value: 'Sam' } });
		await fireEvent.click(submit);

		expect(screen.getByText(strings.forgotPassword.noEmailTitle)).toBeInTheDocument();
		expect(screen.getByText(strings.forgotPassword.noEmailBody)).toBeInTheDocument();
	});

	it('a synchronous throw from forgotPassword itself still lands on the confirmation, never a blank page', async () => {
		// The non-enumeration guarantee has to hold even if forgotPassword never returns a
		// promise at all (a bug in the wrapper, a mock misconfigured upstream) — the empty catch
		// block only helps if it actually catches a throw that happens inside the try, before
		// `submitted` is set.
		vi.mocked(forgotPassword).mockImplementation(() => {
			throw new Error('boom');
		});

		mount(ForgotPasswordPage);

		const input = await screen.findByTestId('forgot-name');
		const submit = screen.getByTestId('forgot-submit');

		await fireEvent.change(input, { target: { value: 'Sam' } });
		await fireEvent.click(submit);

		expect(screen.getByTestId('forgot-confirmation')).toBeInTheDocument();
		expect(screen.queryByTestId('forgot-name')).not.toBeInTheDocument();
	});

	it('the submit button is disabled and shows the working label while the call is in flight, and the confirmation has not appeared yet', async () => {
		let resolveCall: () => void = () => {};
		vi.mocked(forgotPassword).mockReturnValue(
			new Promise((resolve) => {
				resolveCall = () => resolve(undefined);
			})
		);

		mount(ForgotPasswordPage);

		const input = await screen.findByTestId('forgot-name');
		const submit = screen.getByTestId('forgot-submit') as HTMLButtonElement;

		await fireEvent.change(input, { target: { value: 'Sam' } });
		await fireEvent.click(submit);

		expect(submit).toBeDisabled();
		expect(submit).toHaveTextContent(strings.forgotPassword.working);
		expect(screen.queryByTestId('forgot-confirmation')).not.toBeInTheDocument();

		resolveCall();
		await vi.waitFor(() => {
			expect(screen.getByTestId('forgot-confirmation')).toBeInTheDocument();
		});
	});
});
