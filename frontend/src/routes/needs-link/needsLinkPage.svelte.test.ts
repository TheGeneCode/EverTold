import { render as mount, screen } from '@testing-library/svelte';
import { describe, expect, it, vi } from 'vitest';
import NeedsLinkPage from './+page.svelte';
import { fetchHelpContact } from '#lib/api/auth.ts';

vi.mock('$app/paths', () => import('#lib/testing/appPaths.ts').then((m) => m.appPaths()));
vi.mock('#lib/api/auth.ts', () => ({ fetchHelpContact: vi.fn() }));

describe('the needs-link page', () => {
	it('renders a tel: link when a phone exists', async () => {
		vi.mocked(fetchHelpContact).mockResolvedValue({ steward_name: 'Sam', phone: '555-0100' });

		mount(NeedsLinkPage);

		const link = await screen.findByRole('link', { name: /Sam/ });
		expect(link).toHaveAttribute('href', 'tel:555-0100');
	});

	it('renders plain text with no phone, still naming the Steward', async () => {
		vi.mocked(fetchHelpContact).mockResolvedValue({ steward_name: 'Sam', phone: null });

		mount(NeedsLinkPage);

		await screen.findByText(/Ask Sam for a new link/);
		expect(screen.queryByRole('link', { name: /Sam/ })).not.toBeInTheDocument();
	});
});
