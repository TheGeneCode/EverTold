import { fireEvent, render as mount, screen, waitFor } from '@testing-library/svelte';
import { createRawSnippet } from 'svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import ViewerLayout from '../../routes/(viewer)/+layout.svelte';
import AskPage from '../../routes/(viewer)/ask/+page.svelte';
import { fetchHelpContact } from '$lib/api/auth';
import { authState } from '$lib/boot/authState.svelte';
import { db } from '$lib/sync/db';
import { putJournals } from '$lib/sync/mirror';
import { askQuestion } from '$lib/sync/prompts';
import { rememberAuth } from '$lib/sync/session';
import { makeEntry, makeJournal } from '$lib/sync/test-helpers';
import { strings } from '$lib/strings';
import { selectedJournal } from '$lib/viewer/selectedJournal.svelte';

/**
 * One question, asked of both halves of the Viewer shell at once: whose journal is this reader
 * pointed at?
 *
 * The shell's header switcher and the Ask screen are separate components with no props between
 * them, so this is the only place the answer can be held to a single value. The invariant is
 * that there is exactly one such answer — a header naming Alan above a composer addressed to
 * Mary sends a grandchild's question to the wrong grandparent (BACKLOG.md #21).
 */

vi.mock('$app/state', () => ({
	page: { url: new URL('http://localhost/ask'), params: {} }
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
vi.mock('$lib/api/notifications', () => ({
	listNotifications: vi.fn(() => Promise.reject(new Error('offline'))),
	markNotificationRead: vi.fn(),
	markAllNotificationsRead: vi.fn()
}));
// Offline throughout: both halves must reach the same answer from the mirror alone.
vi.mock('$lib/api/journals', () => ({
	listJournals: vi.fn(() => Promise.reject(new Error('offline')))
}));
vi.mock('$lib/api/auth', () => ({ fetchHelpContact: vi.fn() }));
vi.mock('$lib/api/asks', () => ({ listAsks: vi.fn(() => Promise.reject(new Error('offline'))) }));
// The real mirror write, spied so the send can be held to the journal the header actually names.
vi.mock('$lib/sync/prompts', async (importOriginal) => {
	const actual = await importOriginal<typeof import('$lib/sync/prompts')>();
	return { ...actual, askQuestion: vi.fn(actual.askQuestion) };
});

const VIEWER = 'viewer-person';
const MARY = makeJournal({
	id: 'j-mary',
	journaler_person_id: 'mary',
	journaler_display_name: 'Mary'
});
const ALAN = makeJournal({
	id: 'j-alan',
	journaler_person_id: 'alan',
	journaler_display_name: 'Alan'
});
const children = createRawSnippet(() => ({ render: () => '<p>screen</p>' }));

async function setUrl(search = ''): Promise<void> {
	// Cast past the ambient `$app/state` type: the real `page.url` is on a literal-union route
	// type, but this module is mocked above, so the object here is the plain mutable stub.
	const mod = (await import('$app/state')) as unknown as { page: { url: URL } };
	mod.page.url = new URL(`http://localhost/ask${search}`);
}

/** The shell and the screen it wraps, as a reader actually meets them. */
async function mountShellAroundAsk(): Promise<void> {
	mount(ViewerLayout, { props: { children } });
	await screen.findByTestId('journal-switcher');
	mount(AskPage);
}

describe('the viewer’s chosen journal, across the shell and the ask screen', () => {
	beforeEach(async () => {
		vi.clearAllMocks();
		vi.mocked(fetchHelpContact).mockRejectedValue(new Error('offline'));
		await db.entries.clear();
		await db.journals.clear();
		await db.prompts.clear();
		await db.outbox.clear();
		await db.meta.clear();
		localStorage.clear();
		// Named rather than left to the list's own order: Mary is the remembered choice, so
		// every assertion below is about a switch the reader made, not about a default.
		localStorage.setItem('evertold.viewer.journal', 'j-mary');
		// Module-level and outliving any one mount, exactly like `authState`: without this a
		// journal chosen by an earlier case is still selected for this one.
		selectedJournal.forget();
		authState.set(null);
		await setUrl();
		await rememberAuth(db, {
			status: { setup_complete: true, signed_in: true },
			person_id: VIEWER,
			journal_id: null,
			is_steward: false,
			display_name: 'Ruth',
			has_grants: true,
			default_surface: null
		});
		await putJournals(db, [MARY, ALAN]);
	});

	it('offers exactly one "Whose journal?" control on the ask screen', async () => {
		await mountShellAroundAsk();

		await screen.findByLabelText(strings.viewer.askLabel('Mary'));
		expect(screen.getAllByLabelText(strings.viewer.switcherLabel)).toHaveLength(1);
	});

	it('retargets the composer when the reader picks a different name in the header', async () => {
		await mountShellAroundAsk();
		await screen.findByLabelText(strings.viewer.askLabel('Mary'));

		await fireEvent.change(screen.getByTestId('journal-switcher'), {
			target: { value: 'j-alan' }
		});

		expect(await screen.findByLabelText(strings.viewer.askLabel('Alan'))).toBeInTheDocument();
	});

	it('drops a bookmarked ?about when the reader switches journals in the header', async () => {
		// The follow-up context belongs to Mary's story, so once the question is addressed to
		// Alan it must go as a free-standing one — Alan cannot see Mary's entry. The switch is
		// legitimate; carrying the entry id across it would not be.
		await db.entries.put({
			...makeEntry({ id: 'e1', journal_id: 'j-mary', title: 'The wedding' }),
			is_deleted: 0,
			is_conflict: 0
		});
		await setUrl('?about=e1');

		await mountShellAroundAsk();
		await screen.findByTestId('ask-about');

		await fireEvent.change(screen.getByTestId('journal-switcher'), {
			target: { value: 'j-alan' }
		});

		await screen.findByLabelText(strings.viewer.askLabel('Alan'));
		expect(screen.queryByTestId('ask-about')).toBeNull();

		await fireEvent.input(await screen.findByTestId('ask-composer-text'), {
			target: { value: 'Were you there too?' }
		});
		await fireEvent.submit(screen.getByTestId('ask-composer'));

		await waitFor(() =>
			expect(vi.mocked(askQuestion)).toHaveBeenCalledWith(
				'j-alan',
				VIEWER,
				'Were you there too?',
				null,
				'public'
			)
		);
	});

	it('points the header at the journal an ?about entry belongs to', async () => {
		// Arriving from Mary's story while the tab was pointed at Alan: the question must reach
		// Mary, so the header must say Mary too rather than contradicting the composer under it.
		localStorage.setItem('evertold.viewer.journal', 'j-alan');
		await db.entries.put({
			...makeEntry({ id: 'e1', journal_id: 'j-mary', title: 'The wedding' }),
			is_deleted: 0,
			is_conflict: 0
		});
		await setUrl('?about=e1');

		await mountShellAroundAsk();

		await screen.findByLabelText(strings.viewer.askLabel('Mary'));
		await waitFor(() => expect(screen.getByTestId('journal-switcher')).toHaveValue('j-mary'));
	});
});
