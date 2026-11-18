import { fireEvent, render as mount, screen } from '@testing-library/svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import UnsubscribePage from './+page.svelte';
import { fetchAuthStatus } from '#lib/api/auth.ts';
import { saveMyPrefs, type NotificationPrefs } from '#lib/api/prefs.ts';
import { applyUnsubscribe } from '#lib/api/unsubscribe.ts';

const mockUrl = vi.hoisted(() => ({
	current: new URL('http://localhost/unsubscribe?kind=digest')
}));

vi.mock('$app/state', () => ({
	page: {
		get url() {
			return mockUrl.current;
		}
	}
}));
vi.mock('#lib/api/auth.ts', () => ({ fetchAuthStatus: vi.fn() }));
vi.mock('#lib/api/unsubscribe.ts', () => ({ applyUnsubscribe: vi.fn() }));
vi.mock('#lib/api/prefs.ts', () => ({ saveMyPrefs: vi.fn() }));

beforeEach(() => {
	vi.mocked(fetchAuthStatus).mockResolvedValue({ setup_complete: true, signed_in: false });
	vi.mocked(applyUnsubscribe).mockResolvedValue({ ok: true });
	window.location.hash = '#a-raw-token';
});

afterEach(() => {
	vi.clearAllMocks();
	window.location.hash = '';
	mockUrl.current = new URL('http://localhost/unsubscribe?kind=digest');
});

describe('the unsubscribe page', () => {
	it('posts once on mount, even across a re-render', async () => {
		const { rerender } = mount(UnsubscribePage);
		await screen.findByTestId('unsubscribe-done');

		await rerender({});

		expect(applyUnsubscribe).toHaveBeenCalledTimes(1);
	});

	it('reads the token from the hash, not the query; the query supplies the kind', async () => {
		mount(UnsubscribePage);
		await screen.findByTestId('unsubscribe-done');

		expect(applyUnsubscribe).toHaveBeenCalledWith('a-raw-token', 'digest');
	});

	it('never names the person or the address in the done state', async () => {
		mount(UnsubscribePage);

		const done = await screen.findByTestId('unsubscribe-done');
		expect(done.textContent).not.toMatch(/@/);
		expect(done.textContent).not.toMatch(/Sam|Ruth|Mary/);
	});

	it('shows the failed state when the request itself fails', async () => {
		vi.mocked(applyUnsubscribe).mockRejectedValue(new Error('offline'));

		mount(UnsubscribePage);

		expect(await screen.findByTestId('unsubscribe-failed')).toBeInTheDocument();
	});
});

describe('the unsubscribe page — token/kind boundary shapes', () => {
	it('sends an empty-string token when the URL has no hash at all', async () => {
		window.location.hash = '';

		mount(UnsubscribePage);
		await screen.findByTestId('unsubscribe-done');

		expect(applyUnsubscribe).toHaveBeenCalledWith('', 'digest');
	});

	it('treats a bare "#" hash the same as no hash — empty token, not a literal empty string with leading noise', async () => {
		window.location.hash = '#';

		mount(UnsubscribePage);
		await screen.findByTestId('unsubscribe-done');

		expect(applyUnsubscribe).toHaveBeenCalledWith('', 'digest');
	});

	it('falls back to "all" for a missing kind query param', async () => {
		mockUrl.current = new URL('http://localhost/unsubscribe');

		mount(UnsubscribePage);
		await screen.findByTestId('unsubscribe-done');

		expect(applyUnsubscribe).toHaveBeenCalledWith('a-raw-token', 'all');
	});

	it('falls back to "all" for an unrecognized kind value rather than passing it through unvalidated', async () => {
		mockUrl.current = new URL('http://localhost/unsubscribe?kind=everything');

		mount(UnsubscribePage);
		await screen.findByTestId('unsubscribe-done');

		expect(applyUnsubscribe).toHaveBeenCalledWith('a-raw-token', 'all');
	});

	it('accepts "answered" as a valid kind, not just nudge/digest', async () => {
		mockUrl.current = new URL('http://localhost/unsubscribe?kind=answered');

		mount(UnsubscribePage);
		await screen.findByTestId('unsubscribe-done');

		expect(applyUnsubscribe).toHaveBeenCalledWith('a-raw-token', 'answered');
	});

	it('accepts "asked" as a valid kind rather than falling through to "all"', async () => {
		mockUrl.current = new URL('http://localhost/unsubscribe?kind=asked');

		mount(UnsubscribePage);
		await screen.findByTestId('unsubscribe-done');

		expect(applyUnsubscribe).toHaveBeenCalledWith('a-raw-token', 'asked');
	});
});

describe('the unsubscribe page — resubscribe', () => {
	beforeEach(() => {
		vi.mocked(fetchAuthStatus).mockResolvedValue({ setup_complete: true, signed_in: true });
	});

	it('sends every toggle true for kind=all', async () => {
		mockUrl.current = new URL('http://localhost/unsubscribe?kind=all');
		vi.mocked(saveMyPrefs).mockResolvedValue({
			email: 'r@example.com',
			nudge: true,
			digest: true,
			answered: true,
			asked: true
		});

		mount(UnsubscribePage);
		const button = await screen.findByTestId('unsubscribe-resubscribe');
		await fireEvent.click(button);

		await vi.waitFor(() => expect(saveMyPrefs).toHaveBeenCalledTimes(1));
		expect(saveMyPrefs).toHaveBeenCalledWith({
			nudge: true,
			digest: true,
			answered: true,
			asked: true
		});
	});

	it('sends only the one toggle for a specific kind', async () => {
		vi.mocked(saveMyPrefs).mockResolvedValue({
			email: 'r@example.com',
			nudge: false,
			digest: true,
			answered: false,
			asked: false
		});

		mount(UnsubscribePage);
		const button = await screen.findByTestId('unsubscribe-resubscribe');
		await fireEvent.click(button);

		await vi.waitFor(() => expect(saveMyPrefs).toHaveBeenCalledTimes(1));
		expect(saveMyPrefs).toHaveBeenCalledWith({ digest: true });
	});

	it('has no double-submit guard on resubscribe — two rapid clicks before the first PATCH resolves fire two separate PATCHes (bug, pinned not fixed; contrast the page-mount POST above, which the `started` flag guards)', async () => {
		let resolveFirst: (value: NotificationPrefs) => void = () => {};
		vi.mocked(saveMyPrefs).mockReturnValueOnce(
			new Promise<NotificationPrefs>((resolve) => {
				resolveFirst = resolve;
			})
		);
		vi.mocked(saveMyPrefs).mockResolvedValueOnce({
			email: 'r@example.com',
			nudge: false,
			digest: true,
			answered: false,
			asked: false
		});

		mount(UnsubscribePage);
		const button = await screen.findByTestId('unsubscribe-resubscribe');
		await fireEvent.click(button);
		await fireEvent.click(button);
		resolveFirst({
			email: 'r@example.com',
			nudge: false,
			digest: true,
			answered: false,
			asked: false
		});

		await vi.waitFor(() => expect(saveMyPrefs).toHaveBeenCalledTimes(2));
	});
});
