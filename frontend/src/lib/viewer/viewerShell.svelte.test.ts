import { fireEvent, render as mount, screen, waitFor } from '@testing-library/svelte';
import { createRawSnippet } from 'svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import ViewerLayout from '../../routes/(viewer)/+layout.svelte';
import ReadingView from '../../routes/(viewer)/read/[id]/+page.svelte';
import { fetchHelpContact } from '$lib/api/auth';
import { goto } from '$app/navigation';
import { authState } from '$lib/boot/authState.svelte';
import { db } from '$lib/sync/db';
import { putJournals, putReaction } from '$lib/sync/mirror';
import { askQuestion } from '$lib/sync/prompts';
import { rememberAuth, type CachedAuth } from '$lib/sync/session';
import { makeEntry, makeJournal, makeReaction } from '$lib/sync/test-helpers';
import { strings } from '$lib/strings';
import { selectedJournal } from '$lib/viewer/selectedJournal.svelte';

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
vi.mock('$app/paths', () => ({
	resolve: (path: string, params?: Record<string, string>) =>
		params?.id === undefined ? path : `${path}:${params.id}`
}));
vi.mock('$app/navigation', () => ({ afterNavigate: vi.fn(), goto: vi.fn() }));
vi.mock('$lib/sync/engine', () => ({
	engine: { syncNow: vi.fn(() => Promise.resolve()), subscribe: vi.fn(() => () => {}) }
}));
vi.mock('$lib/sync/api', () => ({ syncPull: vi.fn(), syncPush: vi.fn() }));
// The bell rides in the shell's header. Offline here like everything else: it must render as a
// bell with no count rather than as an error.
vi.mock('$lib/api/notifications', () => ({
	listNotifications: vi.fn(() => Promise.reject(new Error('offline'))),
	markNotificationRead: vi.fn(),
	markAllNotificationsRead: vi.fn()
}));
// Offline on purpose: the shell must name the journal from the cache, and the help footer must
// simply not render rather than surfacing an error.
vi.mock('$lib/api/journals', () => ({
	listJournals: vi.fn(() => Promise.reject(new Error('offline')))
}));
vi.mock('$lib/api/auth', () => ({ fetchHelpContact: vi.fn() }));
// The real mirror write by default, spied so the follow-up specs can assert what it was given
// and simulate a rejection without changing every other test's otherwise-real behaviour.
vi.mock('$lib/sync/prompts', async (importOriginal) => {
	const actual = await importOriginal<typeof import('$lib/sync/prompts')>();
	return { ...actual, askQuestion: vi.fn(actual.askQuestion) };
});

const VIEWER = 'viewer-person';
const children = createRawSnippet(() => ({ render: () => '<p>screen</p>' }));

async function setUrl(url: string): Promise<void> {
	// Cast past the ambient `$app/state` type: the real `page.url` is on a literal-union route
	// type, but this module is mocked above, so the object here is really the plain mutable stub
	// the mock returns.
	const mod = (await import('$app/state')) as unknown as { page: { url: URL } };
	mod.page.url = new URL(url);
}

async function seedViewer(): Promise<void> {
	await rememberAuth(db, {
		status: { setup_complete: true, signed_in: true },
		person_id: VIEWER,
		journal_id: null,
		is_steward: false,
		display_name: 'Ruth',
		has_grants: true,
		default_surface: null
	});
}

describe('the viewer shell', () => {
	beforeEach(async () => {
		vi.clearAllMocks();
		vi.mocked(fetchHelpContact).mockRejectedValue(new Error('offline'));
		await setUrl('http://localhost/feed');
		await db.entries.clear();
		await db.journals.clear();
		await db.meta.clear();
		localStorage.clear();
		// Module-level and outliving any one mount, exactly like `authState`: without this a
		// journal chosen by an earlier case is still selected for this one.
		selectedJournal.forget();
		// `authState` is module-level and outlives any one test — without this, a case that ran
		// earlier and published facts would still be sitting there for this one to read.
		authState.set(null);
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

	it('navigates to the newly chosen journal when already reading one (BACKLOG #6)', async () => {
		// A reader already sitting on a journal-scoped route, not just the tab bar's href, is the
		// case that used to leave the old journal on screen — switching from anywhere else never
		// needs a navigation, since the tab's href already points at the right place.
		await setUrl('http://localhost/journals/j-mary');
		await putJournals(db, [
			makeJournal({ id: 'j-mary', journaler_person_id: 'mary', journaler_display_name: 'Mary' }),
			makeJournal({ id: 'j-alan', journaler_person_id: 'alan', journaler_display_name: 'Alan' })
		]);

		mount(ViewerLayout, { props: { children } });

		const select = await screen.findByTestId('journal-switcher');
		await fireEvent.change(select, { target: { value: 'j-alan' } });

		expect(goto).toHaveBeenCalledWith('/(viewer)/journals/[id]:j-alan');
	});

	it("sends a reader on one journal's entry to the journal they just chose (BACKLOG #20)", async () => {
		// A single entry has no counterpart in another journal to refresh into, so the screen under
		// the dropdown becomes the new journal's list — the same not-a-dead-end call item 6 settled
		// one route over. Leaving the reader put is the defect: the header said Alan while the page
		// still showed Mary's memory under an "Ask Mary" button.
		await setUrl('http://localhost/read/e1');
		await putJournals(db, [
			makeJournal({ id: 'j-mary', journaler_person_id: 'mary', journaler_display_name: 'Mary' }),
			makeJournal({ id: 'j-alan', journaler_person_id: 'alan', journaler_display_name: 'Alan' })
		]);

		mount(ViewerLayout, { props: { children } });

		const select = await screen.findByTestId('journal-switcher');
		await fireEvent.change(select, { target: { value: 'j-alan' } });

		expect(goto).toHaveBeenCalledWith('/(viewer)/journals/[id]:j-alan');
	});

	it('re-reads the live pathname on a second switch rather than a mount-time copy', async () => {
		// The interesting case the handoff names: a reader who switches, then navigates (here,
		// simulated the same way `afterNavigate` would land it — by moving `page.url` without
		// remounting the shell), then switches again. A regression that captured `page.url.pathname`
		// once at mount (a `$derived`, a variable read outside `choose()`) would still see the first
		// screen's path and wrongly call `goto` a second time; reading it fresh inside `choose()`
		// must not.
		await setUrl('http://localhost/journals/j-mary');
		await putJournals(db, [
			makeJournal({ id: 'j-mary', journaler_person_id: 'mary', journaler_display_name: 'Mary' }),
			makeJournal({ id: 'j-alan', journaler_person_id: 'alan', journaler_display_name: 'Alan' })
		]);

		mount(ViewerLayout, { props: { children } });

		const select = await screen.findByTestId('journal-switcher');
		await fireEvent.change(select, { target: { value: 'j-alan' } });
		expect(goto).toHaveBeenCalledTimes(1);
		expect(goto).toHaveBeenCalledWith('/(viewer)/journals/[id]:j-alan');

		// The reader lands somewhere not scoped to one journal without the shell remounting.
		await setUrl('http://localhost/feed');
		await fireEvent.change(select, { target: { value: 'j-mary' } });

		// Still just the one call from before: a stale, mount-time pathname would have fired again.
		expect(goto).toHaveBeenCalledTimes(1);
	});

	it('does not navigate away from a screen that already reads every journal', async () => {
		// page.url stays at /feed (the module default). Home is not scoped to one journal, so there
		// is nothing under the dropdown to refresh — the switch retargets the Journal tab and that
		// is the whole of its effect (BACKLOG #20, user decision 2026-09-08).
		await putJournals(db, [
			makeJournal({ id: 'j-mary', journaler_person_id: 'mary', journaler_display_name: 'Mary' }),
			makeJournal({ id: 'j-alan', journaler_person_id: 'alan', journaler_display_name: 'Alan' })
		]);

		mount(ViewerLayout, { props: { children } });

		const select = await screen.findByTestId('journal-switcher');
		await fireEvent.change(select, { target: { value: 'j-alan' } });

		expect(goto).not.toHaveBeenCalled();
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

	it('carries the notification bell in the header slot phase 5 reserved', async () => {
		// §10: a control must not appear somewhere new between visits, which is why the slot
		// shipped empty a phase early rather than the header moving now.
		mount(ViewerLayout, { props: { children } });

		const slot = await screen.findByTestId('viewer-bell-slot');
		expect(slot).toContainElement(screen.getByTestId('bell-open'));
	});

	it('offers no way back to a journal a pure Viewer does not have', async () => {
		await putJournals(db, [makeJournal({ id: 'j-mary' })]);

		mount(ViewerLayout, { props: { children } });

		await screen.findByTestId('tab-journal');
		expect(screen.queryByTestId('shell-switch-journal')).toBeNull();
	});

	it('offers a way back for a Journaler who also reads', async () => {
		// A writer who followed the Family tab in here must never be stranded: the Viewer tab bar
		// has no route to their own writing.
		await rememberAuth(db, {
			status: { setup_complete: true, signed_in: true },
			person_id: VIEWER,
			journal_id: 'j-mine',
			is_steward: false,
			display_name: 'Ruth',
			has_grants: true,
			default_surface: null
		});
		await putJournals(db, [makeJournal({ id: 'j-mary' })]);

		mount(ViewerLayout, { props: { children } });

		expect(await screen.findByTestId('shell-switch-journal')).toHaveAttribute('href', '/home');
	});

	it('offers the admin screen to a Steward — the leg that did not exist before', async () => {
		await rememberAuth(db, {
			status: { setup_complete: true, signed_in: true },
			person_id: VIEWER,
			journal_id: null,
			is_steward: true,
			display_name: 'Ruth',
			has_grants: true,
			default_surface: null
		});
		await putJournals(db, [makeJournal({ id: 'j-mary' })]);

		mount(ViewerLayout, { props: { children } });

		expect(await screen.findByTestId('shell-switch-admin')).toHaveAttribute('href', '/admin');
	});

	it('renders a search tab', async () => {
		await putJournals(db, [makeJournal({ id: 'j-mary' })]);

		mount(ViewerLayout, { props: { children } });

		const search = await screen.findByTestId('tab-search');
		expect(search).toHaveAttribute('href', '/search');
		// Same treatment as its siblings — a fourth tab must not read as a different kind of thing.
		expect(search.className).toContain('min-h-touch-lg');
	});

	it('carries the same §14 help footer as the Journaler shell', async () => {
		// §22: a sibling or spouse reading here is often elderly too — the escape hatch binds
		// exactly as hard as it does for the Journaler.
		vi.mocked(fetchHelpContact).mockResolvedValue({ steward_name: 'Sam', phone: '555-0101' });
		await putJournals(db, [makeJournal({ id: 'j-mary' })]);

		mount(ViewerLayout, { props: { children } });

		const link = await screen.findByRole('link', { name: strings.journaler.needHelpCall('Sam') });
		expect(link).toHaveAttribute('href', 'tel:555-0101');
	});

	// The Viewer shell's help footer is a second, independent implementation of §14 (its own
	// fetchHelpContact().then/.catch in +layout.svelte), not a shared component with the
	// Journaler's — so the no-phone and fetch-rejected branches need their own coverage here
	// rather than relying on journalerShell.svelte.test.ts to stand in for both.
	it('degrades to plain text with no tel: link when there is no phone', async () => {
		vi.mocked(fetchHelpContact).mockResolvedValue({ steward_name: 'Sam', phone: null });
		await putJournals(db, [makeJournal({ id: 'j-mary' })]);

		mount(ViewerLayout, { props: { children } });

		const footer = await screen.findByTestId('help-footer');
		expect(footer).toHaveTextContent(strings.journaler.needHelpNoPhone('Sam'));
		expect(footer.querySelector('a[href^="tel:"]')).toBeNull();
	});

	it('never blocks the rest of the screen when the help-contact fetch fails', async () => {
		vi.mocked(fetchHelpContact).mockRejectedValue(new Error('offline'));
		await putJournals(db, [makeJournal({ id: 'j-mary' })]);

		mount(ViewerLayout, { props: { children } });

		// Something else on the shell finishes mounting first, proving the rejection was reached.
		await screen.findByTestId('tab-journal');
		expect(screen.queryByTestId('help-footer')).toBeNull();
	});
});

describe('the foreground refresh (§ viewer-becomes-journaler phase 3)', () => {
	beforeEach(async () => {
		vi.clearAllMocks();
		vi.mocked(fetchHelpContact).mockRejectedValue(new Error('offline'));
		await setUrl('http://localhost/feed');
		await db.entries.clear();
		await db.journals.clear();
		await db.meta.clear();
		localStorage.clear();
		authState.set(null);
	});

	it('shows no My Journal link for a pure reader', async () => {
		// `guardShell` still reads Dexie, so the shell needs a remembered session to render at
		// all — the same one directly published to `authState` below.
		await seedViewer();
		authState.set({
			status: { setup_complete: true, signed_in: true },
			person_id: VIEWER,
			journal_id: null,
			is_steward: false,
			display_name: 'Ruth',
			has_grants: true,
			default_surface: null
		});
		await putJournals(db, [makeJournal({ id: 'j-mary' })]);

		mount(ViewerLayout, { props: { children } });

		await screen.findByTestId('tab-journal');
		expect(screen.queryByTestId('shell-switch-journal')).toBeNull();
	});

	it('grows the link when a journal arrives', async () => {
		await seedViewer();
		const initial: CachedAuth = {
			status: { setup_complete: true, signed_in: true },
			person_id: VIEWER,
			journal_id: null,
			is_steward: false,
			display_name: 'Ruth',
			has_grants: true,
			default_surface: null
		};
		authState.set(initial);
		await putJournals(db, [makeJournal({ id: 'j-mary' })]);

		mount(ViewerLayout, { props: { children } });

		const feedTab = await screen.findByTestId('tab-feed');
		expect(screen.queryByTestId('shell-switch-journal')).toBeNull();

		// A refresh discovering a newly granted journal of the reader's own — never a
		// navigation, never a remount of the shell that is already on screen.
		authState.set({ ...initial, journal_id: 'j-mine' });

		await waitFor(() => {
			expect(screen.getByTestId('shell-switch-journal')).toHaveAttribute('href', '/home');
		});
		expect(goto).not.toHaveBeenCalled();
		// Same DOM node as before the update — proof the shell updated in place rather than
		// being torn down and remounted.
		expect(screen.getByTestId('tab-feed')).toBe(feedTab);
	});

	it('keeps a fresher boot publish that lands while the Dexie seed is still in flight', async () => {
		// Same race as the Journaler shell's equivalent test, against this shell's own seed IIFE.
		// The seeded Dexie row has no journal of the reader's own; a fresher `authState.set`
		// naming one is applied synchronously right after mount, before the seed's own
		// `readAuth(db)` has resolved. The seed re-checks after its await and stands down, so the
		// link the reader can already see stays where it is.
		//
		// Waits on `tab-feed` rather than `tab-journal` — `tab-journal` only appears once the
		// slower `cachedJournals()`/`refreshJournals()` chain further down the same IIFE has also
		// finished, by which point the seed has already run its course and the race is over
		// before the test could observe the fresher state at all. `tab-feed` renders as soon as
		// `guardShell` (a separate cache read) resolves `allowed`, which races independently.
		await seedViewer();
		await putJournals(db, [makeJournal({ id: 'j-mary' })]);

		mount(ViewerLayout, { props: { children } });
		// Fires before the onMount IIFE's `await readAuth(db)` resolves — a Dexie read always
		// crosses at least one microtask, so this lands first in program order.
		authState.set({
			status: { setup_complete: true, signed_in: true },
			person_id: VIEWER,
			journal_id: 'j-mine',
			is_steward: false,
			display_name: 'Ruth',
			has_grants: true,
			default_surface: null
		});

		await screen.findByTestId('tab-feed');
		await waitFor(() => {
			expect(screen.getByTestId('shell-switch-journal')).toBeInTheDocument();
		});

		// The seed's own `readAuth(db)` resolves with the older, no-own-journal row and discards
		// it: the link stays. A settle-then-assert rather than a single check, so a regression
		// that clobbers it a tick later still fails here.
		await new Promise((tick) => setTimeout(tick, 50));
		expect(screen.getByTestId('shell-switch-journal')).toBeInTheDocument();
	});
});

describe('the viewer reading view', () => {
	beforeEach(async () => {
		vi.clearAllMocks();
		await db.entries.clear();
		await db.journals.clear();
		await db.prompts.clear();
		await db.outbox.clear();
		await db.meta.clear();
		await db.reactions.clear();
		authState.set(null);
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

	it('offers one primary action plus the print keepsake and the reaction bar, and none of the writer’s controls', async () => {
		await seedEntry({ title: 'The wedding' });

		mount(ReadingView);

		const ask = await screen.findByTestId('viewer-entry-ask');
		expect(ask).toHaveTextContent(strings.viewer.readAskAction('Mary'));
		expect(ask.className).toContain('min-h-touch-lg');
		expect(ask.className).toContain('w-full');
		// A Viewer owns none of these, so they must not exist to be mis-tapped.
		expect(screen.queryByTestId('entry-edit-link')).toBeNull();
		expect(screen.queryByTestId('entry-trash')).toBeNull();
		// Asking is still the *primary* action (§3); the reaction bar's own buttons are quiet
		// outlined asides that never navigate, printing and saving a keepsake are `no-print`
		// (invisible on the paper they produce, not absent here — jsdom does not evaluate
		// `@media print`) — this pins the full, ordered set rather than treating any as absent.
		expect(screen.queryAllByRole('button')).toEqual([
			await screen.findByTestId('entry-print'),
			await screen.findByTestId('entry-export'),
			await screen.findByTestId('reaction-0'),
			await screen.findByTestId('reaction-1'),
			await screen.findByTestId('reaction-2'),
			await screen.findByTestId('reaction-3'),
			await screen.findByTestId('reaction-4'),
			await screen.findByTestId('reaction-more'),
			ask
		]);
		expect(screen.queryByTestId('viewer-followup')).toBeNull();
	});

	it('reveals the composer in place rather than navigating away', async () => {
		// §16 counts screens: "tap Ask → type → Send" without leaving the story is one fewer
		// place to get lost, and the story stays on screen to be asked about.
		await seedEntry({ title: 'The wedding' });

		mount(ReadingView);
		await fireEvent.click(await screen.findByTestId('viewer-entry-ask'));

		expect(await screen.findByTestId('viewer-followup')).toBeInTheDocument();
		expect(screen.getByTestId('viewer-entry-read')).toBeInTheDocument();
	});

	it('composes in the plain box, with no life-fact helper or preview', async () => {
		// A Viewer cannot read life facts, so there is nothing to personalize against and
		// nothing to preview.
		await seedEntry();

		mount(ReadingView);
		await fireEvent.click(await screen.findByTestId('viewer-entry-ask'));
		await fireEvent.input(await screen.findByTestId('viewer-followup-text'), {
			target: { value: 'What was {hometown} like?' }
		});

		expect(screen.queryByTestId('viewer-followup-variables')).toBeNull();
		expect(screen.queryByTestId('viewer-followup-preview')).toBeNull();
	});

	it('sends the follow-up against the entry it is about', async () => {
		await seedEntry();

		mount(ReadingView);
		await fireEvent.click(await screen.findByTestId('viewer-entry-ask'));
		await fireEvent.input(await screen.findByTestId('viewer-followup-text'), {
			target: { value: 'Who else was there?' }
		});
		await fireEvent.submit(screen.getByTestId('viewer-followup'));

		await waitFor(() =>
			expect(vi.mocked(askQuestion)).toHaveBeenCalledWith(
				'journal-1',
				VIEWER,
				'Who else was there?',
				'e1',
				'public'
			)
		);
		// Success is loud and warm, and the box stays open: asking a second thing is normal.
		expect(await screen.findByTestId('viewer-followup-sent')).toHaveAttribute('role', 'status');
		expect(screen.getByTestId('viewer-followup')).toBeInTheDocument();
	});

	it('sends the chosen visibility, and resets to public between follow-ups', async () => {
		await seedEntry();

		mount(ReadingView);
		await fireEvent.click(await screen.findByTestId('viewer-entry-ask'));
		await fireEvent.click(await screen.findByTestId('ask-visibility-private'));
		await fireEvent.input(await screen.findByTestId('viewer-followup-text'), {
			target: { value: 'Who else was there?' }
		});
		await fireEvent.submit(screen.getByTestId('viewer-followup'));

		await waitFor(() =>
			expect(vi.mocked(askQuestion)).toHaveBeenLastCalledWith(
				'journal-1',
				VIEWER,
				'Who else was there?',
				'e1',
				'private'
			)
		);
		await screen.findByTestId('viewer-followup-sent');
		// The composer stays open (existing behaviour); the control must not silently carry the
		// first question's privacy into a second one asked without touching it.
		expect(screen.getByTestId('ask-visibility-public')).toBeChecked();

		await fireEvent.input(await screen.findByTestId('viewer-followup-text'), {
			target: { value: 'Were you there too?' }
		});
		await fireEvent.submit(screen.getByTestId('viewer-followup'));

		await waitFor(() =>
			expect(vi.mocked(askQuestion)).toHaveBeenLastCalledWith(
				'journal-1',
				VIEWER,
				'Were you there too?',
				'e1',
				'public'
			)
		);
	});

	it('keeps the typed words when the send fails', async () => {
		await seedEntry();
		vi.mocked(askQuestion).mockRejectedValueOnce(new Error('offline'));

		mount(ReadingView);
		await fireEvent.click(await screen.findByTestId('viewer-entry-ask'));
		const box = (await screen.findByTestId('viewer-followup-text')) as HTMLTextAreaElement;
		await fireEvent.input(box, { target: { value: 'Who else was there?' } });
		await fireEvent.submit(screen.getByTestId('viewer-followup'));

		const status = await screen.findByTestId('viewer-followup-error');
		expect(status).toHaveAttribute('role', 'status');
		expect(box.value).toBe('Who else was there?');
		expect(screen.queryByTestId('viewer-followup-sent')).toBeNull();
	});

	it('does not reset the chosen visibility to public when the send fails', async () => {
		// This is the composer that *stays open* after a send -- the handoff calls this the
		// highest-risk spot for the reset (`viewer/+page` risk area #2): a regression here
		// would leave a failed private follow-up looking public in the box that is about to be
		// resubmitted with the same words. `ask()` only flips `askVisibility` back to `'public'`
		// after `await askQuestion(...)` resolves, so a rejection must leave `private` checked.
		await seedEntry();
		vi.mocked(askQuestion).mockRejectedValueOnce(new Error('offline'));

		mount(ReadingView);
		await fireEvent.click(await screen.findByTestId('viewer-entry-ask'));
		await fireEvent.click(await screen.findByTestId('ask-visibility-private'));
		await fireEvent.input(await screen.findByTestId('viewer-followup-text'), {
			target: { value: 'Who else was there?' }
		});
		await fireEvent.submit(screen.getByTestId('viewer-followup'));

		await screen.findByTestId('viewer-followup-error');
		expect(screen.getByTestId('ask-visibility-private')).toBeChecked();
		expect(screen.queryByTestId('viewer-followup-sent')).toBeNull();
	});

	it('renders kind copy and a way back when the story is not on this device', async () => {
		mount(ReadingView);

		const error = await screen.findByTestId('viewer-entry-error');
		expect(error).toHaveTextContent(strings.viewer.readMissing);
		expect(screen.getByText(strings.viewer.readBack)).toBeInTheDocument();
	});

	// Phase-8 handoff risk area #1: `personId` is set asynchronously, one microtask after `entry`,
	// inside the same `.then()` — so `<ReactionSentences>` briefly mounts with `youPersonId=null`
	// before `personId` resolves. The handoff's own tests only exercise `ReactionSentences` in
	// isolation with a `youPersonId` prop supplied up front; nothing here, through the real route,
	// had ever seeded a reaction and let that resolution actually happen. This confirms the
	// self-correction claim end to end: the reader's own line lands as "You", worded and pinned,
	// once `personId` catches up.
	it("marks the reader's own reaction as You once personId resolves, through the real page", async () => {
		await seedEntry({ title: 'The wedding' });
		const mineRow = {
			...makeReaction({
				id: 'r-mine',
				entry_id: 'e1',
				person_id: VIEWER,
				person_display_name: 'Ruth',
				emoji: '❤️',
				label: 'a heart',
				created_at: '2026-01-01T00:00:00Z'
			}),
			is_deleted: 0
		};
		const theirsRow = {
			...makeReaction({
				id: 'r-theirs',
				entry_id: 'e1',
				person_id: 'someone-else',
				person_display_name: 'Alan',
				emoji: '🫂',
				label: 'a hug',
				created_at: '2026-01-01T00:05:00Z'
			}),
			is_deleted: 0
		};
		await putReaction(db, mineRow);
		await putReaction(db, theirsRow);

		mount(ReadingView);

		await screen.findByTestId('viewer-entry-read');
		expect(await screen.findByText(strings.reactions.readHeading)).toBeInTheDocument();
		expect(screen.queryByText(strings.reactions.entryHeading)).toBeNull();
		const sentences = await screen.findAllByTestId('reaction-sentence');
		expect(sentences).toHaveLength(2);
		const mine = sentences.filter((node) => node.getAttribute('data-mine') === 'true');
		expect(mine).toHaveLength(1);
		expect(mine[0]).toHaveTextContent(`${strings.reactions.you} sent`);
	});

	// The design decision noted in the handoff: `<ReactionSentences>` mounts ungated, directly
	// above `<ReactionBar>` which stays behind `{#if canAsk && personId}`. Nothing exercised the
	// no-`personId` branch through the real route before — a reader with no remembered session
	// (an old device mid-boot, a signed-out visit to a bookmarked link) must still see who reacted,
	// even though they cannot react or ask themselves.
	it('shows the reaction sentences with no reader identity known, while the bar and Ask stay hidden', async () => {
		await seedEntry({ title: 'The wedding' });
		await db.meta.clear(); // undo this describe block's own seedViewer(): no session at all.
		const theirsRow = {
			...makeReaction({
				entry_id: 'e1',
				person_id: 'someone-else',
				person_display_name: 'Alan',
				emoji: '🫂',
				label: 'a hug'
			}),
			is_deleted: 0
		};
		await putReaction(db, theirsRow);

		mount(ReadingView);

		const sentence = await screen.findByTestId('reaction-sentence');
		expect(sentence).toHaveTextContent('Alan sent a hug');
		expect(sentence).not.toHaveAttribute('data-mine');
		expect(screen.queryByTestId('reaction-bar')).toBeNull();
		expect(screen.queryByTestId('viewer-entry-ask')).toBeNull();
	});
});
