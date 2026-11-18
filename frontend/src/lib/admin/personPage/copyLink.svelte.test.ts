import { fireEvent, render as mount, screen } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import PersonPage from '../../../routes/admin/people/[id]/+page.svelte';
import { qrUrl } from '#lib/api/admin.ts';
import { takeIssued } from '#lib/admin/issued.svelte.ts';
import { issuedLink, resetPersonPageMocks } from './helpers';

vi.mock('$app/state', () => import('./mocks').then((m) => m.appState()));
vi.mock('$app/navigation', () => import('./mocks').then((m) => m.appNavigation()));
vi.mock('$app/paths', () => import('#lib/testing/appPaths.ts').then((m) => m.appPaths()));
vi.mock('#lib/admin/issued.svelte', () => import('./mocks').then((m) => m.issued()));
vi.mock('#lib/api/admin.ts', () => import('./mocks').then((m) => m.adminApi()));
vi.mock('#lib/api/adminEmail.ts', () => import('./mocks').then((m) => m.adminEmailApi()));

beforeEach(resetPersonPageMocks);

/**
 * Backlog #4: `copyLink` (`routes/admin/people/[id]/+page.svelte`) set `copied = true` on the
 * way out of both the success path and the `catch`, so the button claimed "Copied" even when
 * the write never happened. That branch is not a corner case: `navigator.clipboard` is
 * `undefined` in any insecure context, which is the ordinary way this app is reached on the
 * family LAN (`http://nas.local:8000`) — jsdom has no `navigator.clipboard` either, so this test
 * exercises exactly that path without stubbing anything.
 */
describe('copy link is honest about whether the clipboard write happened', () => {
	it('does not claim "Copied" when navigator.clipboard is unavailable', async () => {
		vi.mocked(takeIssued).mockReturnValue(issuedLink());
		vi.mocked(qrUrl).mockResolvedValue('data:image/png;base64,');

		mount(PersonPage);
		const copyButton = await screen.findByTestId('link-copy');
		expect(copyButton).toHaveTextContent('Copy link');

		await fireEvent.click(copyButton);

		expect(copyButton).not.toHaveTextContent('Copied');
		expect(await screen.findByTestId('link-copy-failed')).toHaveTextContent(
			"Couldn't copy it for you"
		);
	});

	it('selects the link field text as a fallback so the Steward can still copy by hand', async () => {
		vi.mocked(takeIssued).mockReturnValue(issuedLink());
		vi.mocked(qrUrl).mockResolvedValue('data:image/png;base64,');

		mount(PersonPage);
		const field = await screen.findByTestId<HTMLInputElement>('link-url');
		const selectSpy = vi.spyOn(field, 'select');
		const copyButton = await screen.findByTestId('link-copy');

		await fireEvent.click(copyButton);

		expect(selectSpy).toHaveBeenCalled();
	});
});
