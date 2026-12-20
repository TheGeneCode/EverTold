import { fireEvent, render as mount, screen } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import SetupPage from './+page.svelte';
import { goto } from '$app/navigation';
import { bootstrap } from '#lib/api/auth.ts';
import { ApiError } from '#lib/api/client.ts';
import { strings } from '#lib/strings.ts';

vi.mock('$app/navigation', () => ({ goto: vi.fn() }));
vi.mock('$app/paths', () => import('#lib/testing/appPaths.ts').then((m) => m.appPaths()));
vi.mock('#lib/api/auth.ts', () => ({ bootstrap: vi.fn() }));

beforeEach(() => {
	vi.mocked(bootstrap)
		.mockReset()
		.mockResolvedValue(undefined as never);
	vi.mocked(goto).mockReset().mockResolvedValue(undefined);
});

async function fill(testid: string, value: string) {
	await fireEvent.input(screen.getByTestId(testid), { target: { value } });
}

describe('the setup page — inline errors', () => {
	it('an empty press shows three errors, focuses the code, and calls no API', async () => {
		mount(SetupPage);

		await fireEvent.click(screen.getByTestId('setup-submit'));

		await vi.waitFor(() => {
			expect(screen.getByTestId('setup-code-error')).toBeInTheDocument();
		});
		expect(screen.getByTestId('setup-name-error')).toBeInTheDocument();
		expect(screen.getByTestId('setup-password-error')).toBeInTheDocument();
		expect(document.activeElement).toBe(screen.getByTestId('setup-code'));
		expect(bootstrap).not.toHaveBeenCalled();
	});

	it('a short password names its length, and fixing it clears the error live', async () => {
		mount(SetupPage);
		await fill('setup-code', 'ABCD');
		await fill('setup-name', 'Sam');
		await fill('setup-password', 'short');

		await fireEvent.click(screen.getByTestId('setup-submit'));

		const error = await screen.findByTestId('setup-password-error');
		expect(error).toHaveTextContent(strings.formErrors.passwordTooShort(5, 12));

		await fill('setup-password', 'correct-horse-battery');

		await vi.waitFor(() => {
			expect(screen.queryByTestId('setup-password-error')).toBeNull();
		});
		expect(bootstrap).not.toHaveBeenCalled();
	});

	it('a whitespace-only code is treated as missing', async () => {
		mount(SetupPage);
		await fill('setup-code', '   ');
		await fill('setup-name', 'Sam');
		await fill('setup-password', 'correct-horse-battery');

		await fireEvent.click(screen.getByTestId('setup-submit'));

		await screen.findByTestId('setup-code-error');
		expect(bootstrap).not.toHaveBeenCalled();
	});

	it('a server rejection shows its detail in the form-level error', async () => {
		vi.mocked(bootstrap).mockRejectedValue(new ApiError(400, 'Wrong setup code'));
		mount(SetupPage);
		await fill('setup-code', 'ABCD');
		await fill('setup-name', 'Sam');
		await fill('setup-password', 'correct-horse-battery');

		await fireEvent.click(screen.getByTestId('setup-submit'));

		expect(await screen.findByTestId('auth-error')).toHaveTextContent('Wrong setup code');
		expect(goto).not.toHaveBeenCalled();
	});

	it('a valid press submits with the trimmed code', async () => {
		mount(SetupPage);
		await fill('setup-code', '  ABCD  ');
		await fill('setup-name', 'Sam');
		await fill('setup-password', 'correct-horse-battery');

		await fireEvent.click(screen.getByTestId('setup-submit'));

		await vi.waitFor(() => {
			expect(bootstrap).toHaveBeenCalledTimes(1);
		});
		expect(vi.mocked(bootstrap).mock.calls[0][0]).toMatchObject({ setup_code: 'ABCD' });
	});
});
