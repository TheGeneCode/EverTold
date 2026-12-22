import { fireEvent, render as mount, screen, waitFor } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import AskPage from '../../../routes/(viewer)/ask/+page.svelte';
import { db } from '#lib/sync/db.ts';
import { cachedJournals } from '#lib/sync/journals.ts';
import { putJournals } from '#lib/sync/mirror.ts';
import { askQuestion } from '#lib/sync/prompts.ts';
import { makeEntry, makeJournal } from '#lib/sync/test-helpers.ts';
import { strings } from '#lib/strings.ts';
import { selectedJournal } from '#lib/viewer/selectedJournal.svelte.ts';
import { ALAN, MARY, resetAskPage, seedViewer, setUrl, typeQuestion, VIEWER } from './helpers';

/**
 * On trial here: the journal a question reaches. It comes from the `?about` entry when there
 * is one, otherwise from the remembered selection — sending to the wrong journal would deliver
 * a question to the wrong person.
 */

vi.mock('$app/state', () => import('./mocks').then((m) => m.appState()));
vi.mock('$app/paths', () => import('#lib/testing/appPaths.ts').then((m) => m.appPaths()));
vi.mock('#lib/sync/engine.ts', () => import('./mocks').then((m) => m.syncEngine()));
vi.mock('#lib/sync/api.ts', () => import('./mocks').then((m) => m.syncApi()));
vi.mock('#lib/api/asks.ts', () => import('./mocks').then((m) => m.asksApi()));
vi.mock('#lib/sync/journals.ts', (importOriginal) =>
	import('./mocks').then((m) => m.syncJournals(importOriginal))
);
vi.mock('#lib/sync/prompts.ts', (importOriginal) =>
	import('./mocks').then((m) => m.syncPrompts(importOriginal))
);
vi.mock('#lib/sync/mirror.ts', (importOriginal) =>
	import('./mocks').then((m) => m.syncMirror(importOriginal))
);

describe('the ask screen', () => {
	beforeEach(async () => {
		await resetAskPage();
		vi.mocked(askQuestion).mockImplementation(
			(await vi.importActual<typeof import('#lib/sync/prompts.ts')>('#lib/sync/prompts.ts'))
				.askQuestion
		);
		// Module-level and outliving any one mount, exactly like `authState`: without this a
		// journal chosen by an earlier case is still selected for this one.
		selectedJournal.forget();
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
		// The one "Whose journal?" control is the shell's, and this screen never grows a second
		// one: two identically labelled pickers could name different people.
		expect(screen.queryByTestId('ask-journal')).toBeNull();
		expect(screen.queryByLabelText(strings.viewer.switcherLabel)).toBeNull();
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

	it('carries a bookmarked ?about through to the question it sends', async () => {
		await seedViewer();
		await putJournals(db, [MARY]);
		await db.entries.put({
			...makeEntry({ id: 'e1', journal_id: 'j-mary', title: 'The wedding' }),
			is_deleted: 0,
			is_conflict: 0
		});
		await setUrl('?about=e1');

		mount(AskPage);
		await typeQuestion('Who else was there?');
		await fireEvent.submit(screen.getByTestId('ask-composer'));

		await waitFor(() =>
			expect(vi.mocked(askQuestion)).toHaveBeenCalledWith(
				'j-mary',
				VIEWER,
				'Who else was there?',
				'e1',
				'public',
				null
			)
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
		expect(screen.queryByTestId('ask-composer')).toBeNull();
	});

	it('says something went wrong when there is no session at all', async () => {
		await putJournals(db, [MARY]);
		// No rememberAuth call: a signed-out or never-authenticated device. Not knowing who is
		// asking is a failure, not an empty state — "there is nobody to ask" would be untrue.
		mount(AskPage);

		await waitFor(() => {
			expect(screen.getByTestId('ask-error')).toBeInTheDocument();
		});
		expect(screen.queryByTestId('ask-composer')).toBeNull();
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

	it('drops an ?about entry belonging to a journal this viewer cannot ask into', async () => {
		// The entry is on this device but its journal is the viewer's *own*, which
		// `readableJournals` filters out — so the picker falls back to Mary. Showing "About
		// Ruth's own memory" above a question addressed to Mary would put one person's title
		// over another person's question, and send Mary a follow-up about a story she cannot see.
		localStorage.setItem('evertold.viewer.journal', 'j-mary');
		await seedViewer();
		await putJournals(db, [
			makeJournal({ id: 'j-mine', journaler_person_id: VIEWER, journaler_display_name: 'Ruth' }),
			MARY
		]);
		await db.entries.put({
			...makeEntry({ id: 'e-own', journal_id: 'j-mine', title: "Ruth's own memory" }),
			is_deleted: 0,
			is_conflict: 0
		});
		await setUrl('?about=e-own');

		mount(AskPage);

		// The picker resolved to Mary — the only readable journal — not the entry's own.
		expect(await screen.findByLabelText(strings.viewer.askLabel('Mary'))).toBeInTheDocument();
		expect(screen.queryByTestId('ask-about')).toBeNull();
	});

	it('composes in the plain box, with no life-fact helper or preview', async () => {
		await seedViewer();
		await putJournals(db, [MARY]);

		mount(AskPage);
		await typeQuestion('What was {hometown} like?');

		expect(screen.queryByTestId('ask-composer-variables')).toBeNull();
		expect(screen.queryByTestId('ask-composer-preview')).toBeNull();
	});

	it('sends, trims the text, clears the box, and shows confirmation', async () => {
		await seedViewer();
		await putJournals(db, [MARY]);

		mount(AskPage);
		const box = (await screen.findByTestId('ask-composer-text')) as HTMLTextAreaElement;
		await typeQuestion('  Why? ');
		await fireEvent.submit(screen.getByTestId('ask-composer'));

		await waitFor(() => expect(box.value).toBe(''));
		expect(screen.getByTestId('ask-status')).toHaveTextContent(strings.viewer.askSent);
		expect(vi.mocked(askQuestion)).toHaveBeenCalledWith(
			'j-mary',
			VIEWER,
			'Why?',
			null,
			'public',
			null
		);
	});

	it('sends the chosen visibility, and resets to public after a send', async () => {
		await seedViewer();
		await putJournals(db, [MARY]);

		mount(AskPage);
		await fireEvent.click(await screen.findByTestId('ask-visibility-private'));
		await typeQuestion('Why?');
		await fireEvent.submit(screen.getByTestId('ask-composer'));

		await waitFor(() =>
			expect(vi.mocked(askQuestion)).toHaveBeenCalledWith(
				'j-mary',
				VIEWER,
				'Why?',
				null,
				'private',
				null
			)
		);
		await screen.findByTestId('ask-status');
		expect(screen.getByTestId('ask-visibility-public')).toBeChecked();
	});

	it('does not reset the chosen visibility to public when the send fails', async () => {
		// `send()` sets `askVisibility = 'public'` only *after* `await askQuestion(...)` -- so a
		// rejection must leave the reader's private choice standing, ready for the retry that
		// resubmits the same box. Every existing reset test only exercises the success path; a
		// regression that hoisted the reset above the await (or ran it unconditionally in a
		// `finally`) would silently turn a retried private question public, and nothing here
		// covered that until now -- handoff risk area #2.
		await seedViewer();
		await putJournals(db, [MARY]);
		vi.mocked(askQuestion).mockRejectedValueOnce(new Error('offline'));

		mount(AskPage);
		await fireEvent.click(await screen.findByTestId('ask-visibility-private'));
		await typeQuestion('Why?');
		await fireEvent.submit(screen.getByTestId('ask-composer'));

		await screen.findByTestId('ask-composer-error');
		expect(screen.getByTestId('ask-visibility-private')).toBeChecked();
		expect(screen.queryByTestId('ask-status')).toBeNull();
	});

	describe('shared questions', () => {
		async function seedTwo(): Promise<void> {
			localStorage.setItem('evertold.viewer.journal', 'j-mary');
			await seedViewer();
			await putJournals(db, [MARY, ALAN]);
		}

		it('one recipient sends one op without a group', async () => {
			await seedTwo();

			mount(AskPage);
			await typeQuestion('Why?');
			await fireEvent.submit(screen.getByTestId('ask-composer'));

			await waitFor(() => expect(vi.mocked(askQuestion)).toHaveBeenCalledTimes(1));
			expect(vi.mocked(askQuestion)).toHaveBeenCalledWith(
				'j-mary',
				VIEWER,
				'Why?',
				null,
				'public',
				null
			);
		});

		it('ticking a second Journaler sends two linked ops', async () => {
			await seedTwo();

			mount(AskPage);
			await fireEvent.click(await screen.findByTestId('also-ask-j-alan'));
			await fireEvent.click(screen.getByTestId('ask-visibility-private'));
			await typeQuestion('Why?');
			await fireEvent.submit(screen.getByTestId('ask-composer'));

			await waitFor(() => expect(vi.mocked(askQuestion)).toHaveBeenCalledTimes(2));
			const [first, second] = vi.mocked(askQuestion).mock.calls;
			expect(first?.[0]).toBe('j-mary');
			expect(second?.[0]).toBe('j-alan');
			expect(first?.[5]).toEqual(expect.any(String));
			expect(second?.[5]).toBe(first?.[5]);
			expect(second?.[3]).toBeNull();
			expect(second?.[4]).toBe('private');
			// The ticks are a fresh decision for the next question.
			await screen.findByTestId('ask-status');
			expect(screen.getByTestId('also-ask-j-alan')).not.toBeChecked();
		});

		it('hides the list while asking about a story', async () => {
			await seedTwo();
			await db.entries.put({
				...makeEntry({ id: 'e1', journal_id: 'j-mary', title: 'The wedding' }),
				is_deleted: 0,
				is_conflict: 0
			});
			await setUrl('?about=e1');

			mount(AskPage);

			await screen.findByTestId('ask-about');
			expect(screen.queryByTestId('also-ask')).toBeNull();
		});

		it('the privacy option names every recipient', async () => {
			await seedTwo();

			mount(AskPage);
			await fireEvent.click(await screen.findByTestId('also-ask-j-alan'));

			expect(screen.getByTestId('ask-visibility')).toHaveTextContent(
				strings.viewer.askWhoPrivate('Mary and Alan')
			);
		});
	});

	it('keeps the words on screen and reports a retryable failure when the send rejects', async () => {
		await seedViewer();
		await putJournals(db, [MARY]);
		vi.mocked(askQuestion).mockRejectedValueOnce(new Error('offline'));

		mount(AskPage);
		const box = (await screen.findByTestId('ask-composer-text')) as HTMLTextAreaElement;
		await typeQuestion('Why?');
		await fireEvent.submit(screen.getByTestId('ask-composer'));

		expect(await screen.findByTestId('ask-composer-error')).toHaveTextContent(
			strings.prompts.composeFailed
		);
		expect(box.value).toBe('Why?');
		expect(screen.queryByTestId('ask-status')).toBeNull();
	});
});
