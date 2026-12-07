import { render as mount, screen, waitFor } from '@testing-library/svelte';
import { createRawSnippet } from 'svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fetchHelpContact } from '#lib/api/auth.ts';
import BottomTab from './BottomTab.svelte';
import ShellBody from './ShellBody.svelte';
import { strings } from '#lib/strings.ts';

vi.mock('#lib/api/auth.ts', () => ({ fetchHelpContact: vi.fn() }));

const children = createRawSnippet(() => ({
	render: () => '<p data-testid="screen">screen</p>'
}));
const tabs = createRawSnippet(() => ({ render: () => '<a data-testid="t" href="/x">t</a>' }));

describe('ShellBody', () => {
	beforeEach(() => {
		vi.clearAllMocks();
	});

	it('renders a tel: link, at least 48px tall, when a phone is configured', async () => {
		vi.mocked(fetchHelpContact).mockResolvedValue({ steward_name: 'Sam', phone: '555-0101' });

		mount(ShellBody, { props: { children, tabs } });

		const link = await screen.findByRole('link', { name: strings.journaler.needHelpCall('Sam') });
		expect(link).toHaveAttribute('href', 'tel:555-0101');
		expect(link.className).toContain('min-h-touch');
	});

	it.each([null, ''])('degrades to plain text with no tel: link for phone %j', async (phone) => {
		vi.mocked(fetchHelpContact).mockResolvedValue({ steward_name: 'Sam', phone });

		mount(ShellBody, { props: { children, tabs } });

		const footer = await screen.findByTestId('help-footer');
		expect(footer).toHaveTextContent(strings.journaler.needHelpNoPhone('Sam'));
		expect(footer.querySelector('a[href^="tel:"]')).toBeNull();
	});

	it('renders no footer on a rejected fetch, and the rest still renders', async () => {
		vi.mocked(fetchHelpContact).mockRejectedValue(new Error('offline'));

		mount(ShellBody, { props: { children, tabs } });

		expect(await screen.findByTestId('screen')).toBeInTheDocument();
		expect(screen.getByTestId('t')).toBeInTheDocument();
		await waitFor(() => expect(fetchHelpContact).toHaveBeenCalled());
		expect(screen.queryByTestId('help-footer')).toBeNull();
	});

	it('renders tabs inside the labelled nav and children inside <main>', async () => {
		vi.mocked(fetchHelpContact).mockRejectedValue(new Error('offline'));

		mount(ShellBody, { props: { children, tabs } });

		const nav = await screen.findByRole('navigation', { name: strings.nav.mainLabel });
		expect(nav).toContainElement(screen.getByTestId('t'));
		expect(screen.getByTestId('screen').closest('main')).not.toBeNull();
	});
});

describe('BottomTab', () => {
	const icon = createRawSnippet(() => ({ render: () => '<path d="M0 0" />' }));

	it('sets aria-current only when current', () => {
		mount(BottomTab, { props: { href: '/a', current: true, testid: 'a', label: 'A', icon } });
		mount(BottomTab, { props: { href: '/b', current: false, testid: 'b', label: 'B', icon } });

		expect(screen.getByTestId('a')).toHaveAttribute('aria-current', 'page');
		expect(screen.getByTestId('b')).not.toHaveAttribute('aria-current');
	});

	it('renders the label and optional children', () => {
		const badge = createRawSnippet(() => ({ render: () => '<span data-testid="b">3</span>' }));
		mount(BottomTab, {
			props: { href: '/a', current: false, testid: 'a', label: 'Home', icon, children: badge }
		});

		expect(screen.getByTestId('a')).toHaveTextContent('Home');
		expect(screen.getByTestId('b')).toBeInTheDocument();
	});
});
