import { render as mount, screen } from '@testing-library/svelte';
import { createRawSnippet } from 'svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import ViewerLayout from '../../routes/(viewer)/+layout.svelte';
import ReadingView from '../../routes/(viewer)/read/[id]/+page.svelte';
import { db } from '$lib/sync/db';
import { putJournals } from '$lib/sync/mirror';
import { rememberAuth } from '$lib/sync/session';
import { makeEntry, makeJournal } from '$lib/sync/test-helpers';
import { strings } from '$lib/strings';

/**
 * The Viewer shell and reading view mount from the mirror with no network at all — the same
 * bar the Journaler's screens are held to (UX-PRINCIPLES §22).
 *
 * The specs sit here rather than beside the routes because a `+`-prefixed neighbour is a
 * SvelteKit route file and `*.svelte.test.ts` is not one — see `vite.config.ts`.
 */

vi.mock('$app/state', () => ({
	page: { url: new URL('http://localhost/feed'), params: { id: 'e1' } }
}));
vi.mock('$app/paths', () => ({ resolve: (path: string) => path }));
vi.mock('$lib/sync/engine', () => ({
	engine: { syncNow: vi.fn(() => Promise.resolve()), subscribe: vi.fn(() => () => {}) }
}));
vi.mock('$lib/sync/api', () => ({ syncPull: vi.fn(), syncPush: vi.fn() }));
// Offline on purpose: the shell must name the journal from the cache, and the help footer must
// simply not render rather than surfacing an error.
vi.mock('$lib/api/journals', () => ({
	listJournals: vi.fn(() => Promise.reject(new Error('offline')))
}));
vi.mock('$lib/api/auth', () => ({
	fetchHelpContact: vi.fn(() => Promise.reject(new Error('offline')))
}));

const VIEWER = 'viewer-person';
const children = createRawSnippet(() => ({ render: () => '<p>screen</p>' }));

async function seedViewer(): Promise<void> {
	await rememberAuth(db, {
		status: { setup_complete: true, signed_in: true },
		person_id: VIEWER,
		journal_id: null,
		is_steward: false,
		display_name: 'Ruth',
		has_grants: true
	});
}

describe('the viewer shell', () => {
	beforeEach(async () => {
		vi.clearAllMocks();
		await db.entries.clear();
		await db.journals.clear();
		await db.meta.clear();
		localStorage.clear();
		await seedViewer();
	});

	it('renders three worded tabs, with the active one marked', async () => {
		await putJournals(db, [makeJournal({ id: 'j-mary', journaler_display_name: 'Mary' })]);

		mount(ViewerLayout, { props: { children } });

		const journalTab = await screen.findByTestId('tab-journal');
		expect(screen.getByTestId('tab-feed')).toHaveTextContent(strings.viewer.tabHome);
		expect(journalTab).toHaveTextContent(strings.viewer.tabJournal('Mary'));
		expect(screen.getByTestId('tab-ask')).toHaveTextContent(strings.viewer.tabAsk);
		// The mocked page is on /feed, so Home is the current one and nothing else is.
		expect(screen.getByTestId('tab-feed')).toHaveAttribute('aria-current', 'page');
		expect(journalTab).not.toHaveAttribute('aria-current');
	});

	it('hides the switcher when there is only one journal to read', async () => {
		await putJournals(db, [makeJournal({ id: 'j-mary' })]);

		mount(ViewerLayout, { props: { children } });

		await screen.findByTestId('tab-journal');
		// §19: a control with one option is clutter a reader still has to think about.
		expect(screen.queryByTestId('journal-switcher')).toBeNull();
	});

	it('shows a labelled switcher for two journals', async () => {
		await putJournals(db, [
			makeJournal({ id: 'j-mary', journaler_person_id: 'mary', journaler_display_name: 'Mary' }),
			makeJournal({ id: 'j-alan', journaler_person_id: 'alan', journaler_display_name: 'Alan' })
		]);

		mount(ViewerLayout, { props: { children } });

		const select = await screen.findByTestId('journal-switcher');
		expect(select.tagName).toBe('SELECT');
		// An associated <label>, not a placeholder option: a screen reader must hear what the
		// control is for.
		expect(screen.getByLabelText(strings.viewer.switcherLabel)).toBe(select);
		expect(select).toHaveTextContent('Mary');
		expect(select).toHaveTextContent('Alan');
	});

	it("never offers the viewer's own journal in the shell", async () => {
		await putJournals(db, [
			makeJournal({ id: 'j-mine', journaler_person_id: VIEWER, journaler_display_name: 'Ruth' }),
			makeJournal({ id: 'j-mary', journaler_person_id: 'mary', journaler_display_name: 'Mary' })
		]);

		mount(ViewerLayout, { props: { children } });

		const journalTab = await screen.findByTestId('tab-journal');
		expect(journalTab).toHaveTextContent(strings.viewer.tabJournal('Mary'));
		expect(screen.queryByTestId('journal-switcher')).toBeNull();
	});

	it("reserves the bell's place in the header for phase 6", async () => {
		// §10: a control must not appear somewhere new between visits, so the slot ships empty
		// rather than the header moving later.
		mount(ViewerLayout, { props: { children } });

		expect(await screen.findByTestId('viewer-bell-slot')).toBeInTheDocument();
	});
});

describe('the viewer reading view', () => {
	beforeEach(async () => {
		vi.clearAllMocks();
		await db.entries.clear();
		await db.journals.clear();
		await db.meta.clear();
		await seedViewer();
		await putJournals(db, [
			makeJournal({ id: 'journal-1', journaler_person_id: 'mary', journaler_display_name: 'Mary' })
		]);
	});

	async function seedEntry(overrides: Parameters<typeof makeEntry>[0] = {}): Promise<void> {
		await db.entries.put({
			...makeEntry({ id: 'e1', status: 'published', ...overrides }),
			is_deleted: 0,
			is_conflict: 0
		});
	}

	it('shows the question that sparked the story, above the title', async () => {
		await seedEntry({ title: 'The wedding', answered_prompt_text: 'How did you two meet?' });

		mount(ReadingView);

		const sparked = await screen.findByTestId('viewer-entry-sparked');
		expect(sparked).toHaveTextContent('How did you two meet?');
		expect(sparked).toHaveTextContent(strings.viewer.readSparkedBy);
		// DOCUMENT_POSITION_FOLLOWING: the title comes after the context line in the DOM, which
		// is what makes it read as context rather than as a caption.
		const title = screen.getByRole('heading', { name: 'The wedding' });
		expect(sparked.compareDocumentPosition(title) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
	});

	it('omits the context line entirely when nothing sparked it', async () => {
		await seedEntry({ title: 'The barn fire', answered_prompt_text: null });

		mount(ReadingView);

		await screen.findByTestId('viewer-entry-read');
		expect(screen.queryByTestId('viewer-entry-sparked')).toBeNull();
	});

	it('offers exactly one primary action, and none of the writer’s controls', async () => {
		await seedEntry({ title: 'The wedding' });

		mount(ReadingView);

		const ask = await screen.findByTestId('viewer-entry-ask');
		expect(ask).toHaveTextContent(strings.viewer.readAskAction('Mary'));
		expect(ask.className).toContain('min-h-touch-lg');
		expect(ask.className).toContain('w-full');
		// A Viewer owns none of these, so they must not exist to be mis-tapped.
		expect(screen.queryByTestId('entry-edit-link')).toBeNull();
		expect(screen.queryByTestId('entry-trash')).toBeNull();
		expect(screen.queryAllByRole('button')).toEqual([]);
	});

	it('carries the entry through to the ask screen', async () => {
		await seedEntry();

		mount(ReadingView);

		expect(await screen.findByTestId('viewer-entry-ask')).toHaveAttribute('href', '/ask?about=e1');
	});

	it('renders kind copy and a way back when the story is not on this device', async () => {
		mount(ReadingView);

		const error = await screen.findByTestId('viewer-entry-error');
		expect(error).toHaveTextContent(strings.viewer.readMissing);
		expect(screen.getByText(strings.viewer.readBack)).toBeInTheDocument();
	});
});
