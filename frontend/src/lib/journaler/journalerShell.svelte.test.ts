import { render as mount, screen } from '@testing-library/svelte';
import { createRawSnippet } from 'svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import JournalerLayout from '../../routes/(journaler)/+layout.svelte';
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
vi.mock('$app/navigation', () => ({ afterNavigate: vi.fn() }));
vi.mock('$lib/sync/engine', () => ({
	engine: { syncNow: vi.fn(() => Promise.resolve()), subscribe: vi.fn(() => () => {}) }
}));
vi.mock('$lib/sync/api', () => ({ syncPull: vi.fn(), syncPush: vi.fn() }));
vi.mock('$lib/api/auth', () => ({
	fetchHelpContact: vi.fn(() => Promise.reject(new Error('offline')))
}));

const children = createRawSnippet(() => ({ render: () => '<p>screen</p>' }));

async function seedJournaler(hasGrants: boolean): Promise<void> {
	await rememberAuth(db, {
		status: { setup_complete: true, signed_in: true },
		person_id: 'mary',
		journal_id: 'j-mary',
		is_steward: false,
		display_name: 'Mary',
		has_grants: hasGrants
	});
}

describe('the journaler tab bar', () => {
	beforeEach(async () => {
		vi.clearAllMocks();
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
