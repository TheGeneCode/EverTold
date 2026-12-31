import { render as mount, screen } from '@testing-library/svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import RootLayout from '../routes/+layout.svelte';
import { fetchAuthStatus, type AuthStatus } from '#lib/api/auth.ts';
import { ApiError } from '#lib/api/client.ts';
import { strings } from '#lib/strings.ts';

/**
 * The root layout's slow-boot line. A boot that succeeds after the line is up is covered by
 * `e2e/button-feedback.spec.ts`; these are the threshold and the failure it cannot time.
 */

vi.mock('$app/navigation', () => ({ goto: vi.fn() }));
vi.mock('$app/paths', () => import('#lib/testing/appPaths.ts').then((m) => m.appPaths()));
vi.mock('$app/state', () => ({ page: { url: new URL('http://localhost/login') } }));
vi.mock('#lib/api/auth.ts', () => ({ fetchAuthStatus: vi.fn() }));
vi.mock('#lib/boot/identity.ts', () => ({ identity: vi.fn(), refreshIdentity: vi.fn() }));
vi.mock('#lib/features/store.svelte.ts', () => ({ refreshFeatures: vi.fn() }));
vi.mock('#lib/pwa/storage.ts', () => ({ requestPersistence: vi.fn() }));
vi.mock('#lib/pwa/update.ts', () => ({ watchForUpdates: vi.fn() }));
vi.mock('#lib/sync/db.ts', () => ({ db: {} }));
vi.mock('#lib/sync/engine.ts', () => ({ engine: {} }));
vi.mock('#lib/sync/mirror.ts', () => ({ wipeMirror: vi.fn() }));
vi.mock('#lib/sync/session.ts', () => ({ forgetAuth: vi.fn(), readAuth: vi.fn() }));

beforeEach(() => {
	vi.useFakeTimers();
});

afterEach(() => {
	vi.useRealTimers();
});

describe('root layout slow boot', () => {
	it('stays blank until 400ms, then says it is loading', async () => {
		vi.mocked(fetchAuthStatus).mockReturnValue(new Promise<AuthStatus>(() => {}));
		mount(RootLayout);

		await vi.advanceTimersByTimeAsync(399);
		expect(screen.queryByTestId('boot-loading')).not.toBeInTheDocument();

		await vi.advanceTimersByTimeAsync(1);
		const line = screen.getByRole('status');
		expect(line).toHaveTextContent(strings.errors.loading);
		expect(line).toHaveAttribute('data-busy');
	});

	it('replaces the line with the boot error when a slow boot fails', async () => {
		let fail!: (reason: unknown) => void;
		vi.mocked(fetchAuthStatus).mockReturnValue(
			new Promise<AuthStatus>((_resolve, reject) => (fail = reject))
		);
		mount(RootLayout);
		await vi.advanceTimersByTimeAsync(400);
		expect(screen.getByTestId('boot-loading')).toBeInTheDocument();

		fail(new ApiError(500, 'broken'));
		await vi.advanceTimersByTimeAsync(0);

		expect(screen.getByTestId('boot-error')).toBeInTheDocument();
		expect(screen.queryByTestId('boot-loading')).not.toBeInTheDocument();
	});
});
