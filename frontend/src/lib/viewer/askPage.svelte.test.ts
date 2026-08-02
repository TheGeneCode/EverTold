import { fireEvent, render as mount, screen, waitFor } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import AskPage from '../../routes/(viewer)/ask/+page.svelte';
import { db } from '$lib/sync/db';
import { cachedJournals } from '$lib/sync/journals';
import { putJournals } from '$lib/sync/mirror';
import { askQuestion } from '$lib/sync/prompts';
import { rememberAuth } from '$lib/sync/session';
import { makeEntry, makeJournal } from '$lib/sync/test-helpers';
import { strings } from '$lib/strings';

/**
 * The handoff names `(viewer)/ask` its top risk: "picks the journal from the `?about` entry
 * when present, otherwise the remembered selection; sending to the wrong journal would deliver
 * a question to the wrong person." These specs exercise exactly that branch, plus what happens
 * when the load itself fails.
 */

vi.mock('$app/state', () => ({ page: { url: new URL('http://localhost/ask') } }));
vi.mock('$lib/sync/engine', () => ({
	engine: { syncNow: vi.fn(() => Promise.resolve()), subscribe: vi.fn(() => () => {}) }
}));
vi.mock('$lib/sync/api', () => ({ syncPull: vi.fn(), syncPush: vi.fn() }));
// Real implementations by default (a Dexie read, and the real mirror-write), overridden per
// test to simulate a load-time or send-time failure without changing every other test's
// otherwise-real behaviour.
vi.mock('$lib/sync/journals', async (importOriginal) => {
	const actual = await importOriginal<typeof import('$lib/sync/journals')>();
	return { ...actual, cachedJournals: vi.fn(actual.cachedJournals) };
});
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

async function setUrl(search = ''): Promise<void> {
	// Cast past the ambient `$app/state` type: the real `page.url.pathname` is a literal union
	// of known routes, but this module is mocked (see `vi.mock('$app/state', ...)` above), so
	// the object here is really the plain mutable stub the mock returns.
	const mod = (await import('$app/state')) as unknown as { page: { url: URL } };
	mod.page.url = new URL(`http://localhost/ask${search}`);
}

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

describe('the ask screen', () => {
	beforeEach(async () => {
		vi.clearAllMocks();
		vi.mocked(cachedJournals).mockImplementation(
			(await vi.importActual<typeof import('$lib/sync/journals')>('$lib/sync/journals'))
				.cachedJournals
		);
		vi.mocked(askQuestion).mockImplementation(
			(await vi.importActual<typeof import('$lib/sync/prompts')>('$lib/sync/prompts')).askQuestion
		);
		await db.entries.clear();
		await db.journals.clear();
		await db.prompts.clear();
		await db.outbox.clear();
		await db.meta.clear();
		localStorage.clear();
		await setUrl();
	});

	it('falls back to the only readable journal when nothing was remembered and there is no ?about', async () => {
		await seedViewer();
		await putJournals(db, [MARY]);

		mount(AskPage);

		expect(await screen.findByLabelText(strings.viewer.askLabel('Mary'))).toBeInTheDocument();
		expect(screen.queryByTestId('ask-about')).toBeNull();
	});

	it('honours the remembered journal over the first one', async () => {
		localStorage.setItem('evertold.viewer.journal', 'j-alan');
		await seedViewer();
		await putJournals(db, [MARY, ALAN]);

		mount(AskPage);

		expect(await screen.findByLabelText(strings.viewer.askLabel('Alan'))).toBeInTheDocument();
	});

	it('uses the about entry’s own journal even when a different one is remembered', async () => {
		// The named failure mode: asking about Mary's story while the tab is pointed at Alan's
		// must still reach Mary, not Alan.
		localStorage.setItem('evertold.viewer.journal', 'j-alan');
		await seedViewer();
		await putJournals(db, [MARY, ALAN]);
		await db.entries.put({
			...makeEntry({ id: 'e1', journal_id: 'j-mary', title: 'The wedding' }),
			is_deleted: 0,
			is_conflict: 0
		});
		await setUrl('?about=e1');

		mount(AskPage);

		expect(await screen.findByLabelText(strings.viewer.askLabel('Mary'))).toBeInTheDocument();
		expect(screen.getByTestId('ask-about')).toHaveTextContent(
			strings.viewer.askAbout('The wedding')
		);
	});

	it('falls back to the remembered selection when the about entry is not on this device', async () => {
		localStorage.setItem('evertold.viewer.journal', 'j-alan');
		await seedViewer();
		await putJournals(db, [MARY, ALAN]);
		await setUrl('?about=missing-entry');

		mount(AskPage);

		expect(await screen.findByLabelText(strings.viewer.askLabel('Alan'))).toBeInTheDocument();
		expect(screen.queryByTestId('ask-about')).toBeNull();
	});

	it('shows the "nothing to ask" state when there is nothing readable', async () => {
		await seedViewer();
		await putJournals(db, [makeJournal({ id: 'j-mine', journaler_person_id: VIEWER })]);

		mount(AskPage);

		expect(await screen.findByTestId('ask-nobody')).toHaveTextContent(strings.viewer.askNobody);
		expect(screen.queryByTestId('ask-text')).toBeNull();
	});

	it('says something went wrong when there is no session at all', async () => {
		await putJournals(db, [MARY]);
		// No rememberAuth call: a signed-out or never-authenticated device. Not knowing who is
		// asking is a failure, not an empty state — "there is nobody to ask" would be untrue.
		mount(AskPage);

		await waitFor(() => {
			expect(screen.getByTestId('ask-error')).toBeInTheDocument();
		});
		expect(screen.queryByTestId('ask-text')).toBeNull();
		expect(screen.queryByTestId('ask-nobody')).toBeNull();
	});

	it('a failed load says so, rather than claiming there is nobody to ask', async () => {
		// "There is no journal to ask about yet" would be literally false while a journal does
		// exist — §13's truth-telling rule applies hardest when something has gone wrong.
		await seedViewer();
		await putJournals(db, [MARY]);
		vi.mocked(cachedJournals).mockRejectedValueOnce(new Error('boom'));

		mount(AskPage);

		expect(await screen.findByTestId('ask-error')).toHaveTextContent(strings.errors.generic);
		expect(screen.queryByTestId('ask-nobody')).toBeNull();
	});

	it('disables send for whitespace-only text', async () => {
		await seedViewer();
		await putJournals(db, [MARY]);

		mount(AskPage);
		const textarea = await screen.findByTestId('ask-text');
		const submit = screen.getByTestId('ask-submit');
		expect(submit).toBeDisabled();

		await fireEvent.input(textarea, { target: { value: '   ' } });
		expect(submit).toBeDisabled();

		await fireEvent.input(textarea, { target: { value: '  Why? ' } });
		expect(submit).toBeEnabled();
	});

	it('sends, trims the text, clears the box, and shows confirmation', async () => {
		await seedViewer();
		await putJournals(db, [MARY]);

		mount(AskPage);
		const textarea = (await screen.findByTestId('ask-text')) as HTMLTextAreaElement;
		await fireEvent.input(textarea, { target: { value: '  Why? ' } });
		await fireEvent.click(screen.getByTestId('ask-submit'));

		await waitFor(() => expect(textarea.value).toBe(''));
		expect(screen.getByTestId('ask-status')).toHaveTextContent(strings.viewer.askSent);
		expect(vi.mocked(askQuestion)).toHaveBeenCalledWith('j-mary', VIEWER, 'Why?', null);
	});

	it('keeps the words on screen and reports a retryable failure when the send rejects', async () => {
		await seedViewer();
		await putJournals(db, [MARY]);
		vi.mocked(askQuestion).mockRejectedValueOnce(new Error('offline'));

		mount(AskPage);
		const textarea = (await screen.findByTestId('ask-text')) as HTMLTextAreaElement;
		await fireEvent.input(textarea, { target: { value: 'Why?' } });
		await fireEvent.click(screen.getByTestId('ask-submit'));

		const status = await screen.findByTestId('ask-status');
		expect(status).toHaveTextContent(strings.prompts.composeFailed);
		expect(textarea.value).toBe('Why?');
	});
});
