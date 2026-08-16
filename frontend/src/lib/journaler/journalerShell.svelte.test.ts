import { render as mount, screen } from '@testing-library/svelte';
import { createRawSnippet } from 'svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import JournalerLayout from '../../routes/(journaler)/+layout.svelte';
import { fetchHelpContact } from '$lib/api/auth';
import { db } from '$lib/sync/db';
import { rememberAuth } from '$lib/sync/session';
import { strings } from '$lib/strings';

/**
 * The tab bar is the elder's whole map of the app (§2), so what is in it is load-bearing.
 *
 * The fifth tab is a property of the *person*, not of the screen: a Journaler who also reads a
 * sibling's journal always has it, and one who does not never sees it appear (§10).
 */

vi.mock('$app/state', () => ({ page: { url: new URL('http://localhost/home') } }));
vi.mock('$app/paths', () => ({ resolve: (path: string) => path }));
vi.mock('$app/navigation', () => ({ afterNavigate: vi.fn(), goto: vi.fn() }));
vi.mock('$lib/sync/engine', () => ({
	engine: { syncNow: vi.fn(() => Promise.resolve()), subscribe: vi.fn(() => () => {}) }
}));
vi.mock('$lib/sync/api', () => ({ syncPull: vi.fn(), syncPush: vi.fn() }));
vi.mock('$lib/api/auth', () => ({
	fetchHelpContact: vi.fn(),
	fetchMe: vi.fn(() =>
		Promise.resolve({
			id: 'mary',
			display_name: 'Mary',
			is_steward: false,
			email: null,
			phone: null
		})
	),
	logout: vi.fn(),
	saveMyEmail: vi.fn()
}));
// `guardShell`'s network fallback, only reached when a test mounts with no remembered session
// (see "renders four tabs when there is no remembered session to read grants from" below) —
// every other test here seeds one and never touches this.
vi.mock('$lib/api/journals', () => ({
	listJournals: vi.fn(() =>
		Promise.resolve([{ id: 'j-mary', journaler_person_id: 'mary', journaler_display_name: 'Mary' }])
	)
}));

const children = createRawSnippet(() => ({ render: () => '<p>screen</p>' }));

async function seedJournaler(hasGrants: boolean, isSteward = false): Promise<void> {
	await rememberAuth(db, {
		status: { setup_complete: true, signed_in: true },
		person_id: 'mary',
		journal_id: 'j-mary',
		is_steward: isSteward,
		display_name: 'Mary',
		has_grants: hasGrants,
		default_surface: null
	});
}

describe('the journaler tab bar', () => {
	beforeEach(async () => {
		vi.clearAllMocks();
		vi.mocked(fetchHelpContact).mockRejectedValue(new Error('offline'));
		await db.entries.clear();
		await db.meta.clear();
	});

	it('hides Family for a writer with nothing to read', async () => {
		await seedJournaler(false);

		mount(JournalerLayout, { props: { children } });

		expect(await screen.findByTestId('tab-home')).toBeInTheDocument();
		expect(screen.getByTestId('tab-write')).toBeInTheDocument();
		expect(screen.getByTestId('tab-questions')).toBeInTheDocument();
		expect(screen.getByTestId('tab-journal')).toBeInTheDocument();
		expect(screen.queryByTestId('tab-family')).toBeNull();
	});

	it('shows Family, pointing at the feed, for a writer who also reads', async () => {
		await seedJournaler(true);

		mount(JournalerLayout, { props: { children } });

		const family = await screen.findByTestId('tab-family');
		expect(family).toHaveTextContent(strings.journaler.tabFamily);
		expect(family).toHaveAttribute('href', '/feed');
		// Same treatment as its siblings — a fifth tab must not read as a different kind of thing.
		expect(family.className).toContain('min-h-touch-lg');
	});

	it('renders four tabs when there is no remembered session to read grants from', async () => {
		mount(JournalerLayout, { props: { children } });

		expect(await screen.findByTestId('tab-home')).toBeInTheDocument();
		expect(screen.queryByTestId('tab-family')).toBeNull();
	});

	it('renders a header search link', async () => {
		await seedJournaler(false);

		mount(JournalerLayout, { props: { children } });

		const search = await screen.findByTestId('journaler-search');
		expect(search).toHaveAttribute('href', '/find');
		// The tab bar itself is untouched — search lives in the header, not as a sixth tab.
		expect(screen.getByTestId('tab-home')).toBeInTheDocument();
		expect(screen.getByTestId('tab-write')).toBeInTheDocument();
		expect(screen.getByTestId('tab-questions')).toBeInTheDocument();
		expect(screen.getByTestId('tab-journal')).toBeInTheDocument();
		expect(screen.queryByTestId('tab-search')).toBeNull();
	});
});

describe('the admin link for a Steward who writes', () => {
	beforeEach(async () => {
		vi.clearAllMocks();
		vi.mocked(fetchHelpContact).mockRejectedValue(new Error('offline'));
		await db.entries.clear();
		await db.meta.clear();
	});

	it('shows the admin link for a Steward', async () => {
		await seedJournaler(false, true);

		mount(JournalerLayout, { props: { children } });

		const link = await screen.findByTestId('journaler-back-to-admin');
		expect(link).toHaveAttribute('href', '/admin');
		expect(link).toHaveTextContent(strings.journaler.backToAdmin);
	});

	it("hides it for an ordinary writer — a pure Journaler's header is untouched", async () => {
		await seedJournaler(false, false);

		mount(JournalerLayout, { props: { children } });

		await screen.findByTestId('tab-home');
		expect(screen.queryByTestId('journaler-back-to-admin')).toBeNull();
	});
});

describe('the help footer (§14)', () => {
	beforeEach(async () => {
		vi.clearAllMocks();
		await db.entries.clear();
		await db.meta.clear();
		await seedJournaler(false);
	});

	it('renders a tel: link, at least 48px tall, when a phone is configured', async () => {
		vi.mocked(fetchHelpContact).mockResolvedValue({ steward_name: 'Sam', phone: '555-0101' });

		mount(JournalerLayout, { props: { children } });

		const link = await screen.findByRole('link', { name: strings.journaler.needHelpCall('Sam') });
		expect(link).toHaveAttribute('href', 'tel:555-0101');
		expect(link.className).toContain('min-h-touch');
	});

	it('degrades to plain text with no tel: link when there is no phone', async () => {
		vi.mocked(fetchHelpContact).mockResolvedValue({ steward_name: 'Sam', phone: null });

		mount(JournalerLayout, { props: { children } });

		const footer = await screen.findByTestId('help-footer');
		expect(footer).toHaveTextContent(strings.journaler.needHelpNoPhone('Sam'));
		expect(footer.querySelector('a[href^="tel:"]')).toBeNull();
	});

	it('never blocks the rest of the screen when the fetch fails', async () => {
		vi.mocked(fetchHelpContact).mockRejectedValue(new Error('offline'));

		mount(JournalerLayout, { props: { children } });

		// Something else on the shell finishes mounting first, proving the rejection was reached.
		await screen.findByTestId('tab-home');
		expect(screen.queryByTestId('help-footer')).toBeNull();
	});

	it('treats an empty-string phone the same as no phone at all', async () => {
		// `{#if help.phone}` is a truthiness check, so '' takes the same falsy branch as null —
		// this pins that an empty string from the backend degrades rather than rendering a bare
		// `href="tel:"` link.
		vi.mocked(fetchHelpContact).mockResolvedValue({ steward_name: 'Sam', phone: '' });

		mount(JournalerLayout, { props: { children } });

		const footer = await screen.findByTestId('help-footer');
		expect(footer).toHaveTextContent(strings.journaler.needHelpNoPhone('Sam'));
		expect(footer.querySelector('a[href^="tel:"]')).toBeNull();
	});
});
