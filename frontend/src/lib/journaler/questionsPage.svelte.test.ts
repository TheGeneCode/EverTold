import { fireEvent, render as mount, screen } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import QuestionsPage from '../../routes/(journaler)/questions/+page.svelte';
import { db } from '#lib/sync/db.ts';
import { engine } from '#lib/sync/engine.ts';
import { putEntry, putPrompt } from '#lib/sync/mirror.ts';
import { listPile } from '#lib/sync/prompts.ts';
import { rememberAuth } from '#lib/sync/session.ts';
import { makeEntry, makePrompt } from '#lib/sync/test-helpers.ts';
import { strings } from '#lib/strings.ts';

vi.mock('#lib/sync/prompts.ts', async (importOriginal) => {
	const actual = await importOriginal<typeof import('#lib/sync/prompts.ts')>();
	return { ...actual, listPile: vi.fn(actual.listPile) };
});

/**
 * A question from family reads as a person, not as more work — which is the whole point of
 * naming the asker above the words.
 */

vi.mock('$app/paths', () => import('#lib/testing/appPaths.ts').then((m) => m.appPaths()));
vi.mock('#lib/sync/engine.ts', () => ({
	engine: { syncNow: vi.fn(() => Promise.resolve()), subscribe: vi.fn(() => () => {}) }
}));
vi.mock('#lib/sync/api.ts', () => ({ syncPull: vi.fn(), syncPush: vi.fn() }));
vi.mock('#lib/api/prompts.ts', () => ({ composeFanout: vi.fn() }));

const JOURNAL = 'journal-1';

async function seedJournaler(): Promise<void> {
	await rememberAuth(db, {
		status: { setup_complete: true, signed_in: true },
		person_id: 'mary',
		journal_id: JOURNAL,
		is_steward: false,
		display_name: 'Mary',
		has_grants: false,
		default_surface: null
	});
}

describe('the journaler questions screen', () => {
	beforeEach(async () => {
		vi.clearAllMocks();
		await db.entries.clear();
		await db.prompts.clear();
		await db.facts.clear();
		await db.meta.clear();
		await seedJournaler();
	});

	it('names the asker above the question', async () => {
		await putPrompt(db, makePrompt({ id: 'p-1', source: 'custom', author_display_name: 'Ruth' }));

		mount(QuestionsPage);

		expect(await screen.findByTestId('question-attribution')).toHaveTextContent(
			strings.prompts.fromPerson('Ruth')
		);
		expect(screen.queryByTestId('question-source')).toBeNull();
	});

	it('names the other recipients', async () => {
		await putPrompt(db, makePrompt({ id: 'p-1', also_asked_names: ['Grandpa'] }));

		mount(QuestionsPage);

		expect(await screen.findByTestId('question-also-asked')).toHaveTextContent(
			'Grandpa was asked this too.'
		);
	});

	it('stays silent without other recipients', async () => {
		await putPrompt(db, makePrompt({ id: 'p-1', also_asked_names: null }));

		mount(QuestionsPage);

		await screen.findByTestId('question-text');
		expect(screen.queryByTestId('question-also-asked')).toBeNull();
	});

	it('falls back to where it came from when nobody was named', async () => {
		// A reservoir draw has no author at all, and an offline-composed row has not been named
		// by the server yet — both land here.
		await putPrompt(db, makePrompt({ id: 'p-1', source: 'reservoir' }));

		mount(QuestionsPage);

		expect(await screen.findByTestId('question-source')).toHaveTextContent(
			strings.prompts.fromLibrary
		);
		expect(screen.queryByTestId('question-attribution')).toBeNull();
	});

	it('links a follow-up to the story it is about', async () => {
		await putEntry(db, makeEntry({ id: 'e1', journal_id: JOURNAL, title: 'The wedding' }));
		await putPrompt(
			db,
			makePrompt({
				id: 'p-1',
				source: 'followup',
				about_entry_id: 'e1',
				author_display_name: 'Ruth'
			})
		);

		mount(QuestionsPage);

		const link = await screen.findByTestId('question-about');
		expect(link).toHaveTextContent(strings.prompts.aboutAnEntry);
		expect(link).toHaveAttribute('href', '/entries/e1');
	});

	it('offers no link to a story this device does not hold', async () => {
		// A link into the "we could not find that" screen is worse than no link at all.
		await putPrompt(db, makePrompt({ id: 'p-1', source: 'followup', about_entry_id: 'gone' }));

		mount(QuestionsPage);

		await screen.findByTestId('question-row');
		expect(screen.queryByTestId('question-about')).toBeNull();
	});

	it('still links to a story that has since been trashed', async () => {
		// `getEntry` (`getMirrorEntry`) has no `is_deleted` filter, unlike every list read in
		// mirror.ts — so a trashed entry is still "in the mirror" as far as `aboutInMirror` is
		// concerned. Recording the current behaviour rather than assuming the trash boundary is
		// honoured here: the link is offered, and would land on whatever the entries route does
		// with a trashed id (untested by this suite).
		await putEntry(
			db,
			makeEntry({
				id: 'e1',
				journal_id: JOURNAL,
				title: 'The wedding',
				deleted_at: '2026-02-01T00:00:00Z'
			})
		);
		await putPrompt(
			db,
			makePrompt({
				id: 'p-1',
				source: 'followup',
				about_entry_id: 'e1',
				author_display_name: 'Ruth'
			})
		);

		mount(QuestionsPage);

		const link = await screen.findByTestId('question-about');
		expect(link).toHaveAttribute('href', '/entries/e1');
	});

	it('picks up a story that arrives after the initial render, via the engine subscription', async () => {
		// The pile can load before a background pull lands the entry a follow-up points at.
		// `aboutInMirror` must be recomputed on the next engine-triggered refresh, not just once
		// at mount — otherwise a link would stay missing until the reader left and came back.
		let onSync: ((state: 'idle' | 'syncing' | 'offline') => void) | undefined;
		vi.mocked(engine.subscribe).mockImplementation((listener) => {
			onSync = listener;
			return () => {};
		});
		await putPrompt(
			db,
			makePrompt({
				id: 'p-1',
				source: 'followup',
				about_entry_id: 'e1',
				author_display_name: 'Ruth'
			})
		);

		mount(QuestionsPage);
		await screen.findByTestId('question-row');
		expect(screen.queryByTestId('question-about')).toBeNull();

		await putEntry(db, makeEntry({ id: 'e1', journal_id: JOURNAL, title: 'The wedding' }));
		onSync?.('idle');

		expect(await screen.findByTestId('question-about')).toHaveAttribute('href', '/entries/e1');
	});

	it('a refresh failure right after composing successfully reads as the compose having failed', async () => {
		// `compose()` is `await composePrompt(id, text); await refresh(id);` — if the *second*
		// call throws (here, `listPile` hitting a bad transaction), `composePrompt` has already
		// written the question to the mirror and outbox, but `PromptComposer` cannot see that:
		// it only sees `compose()` rejecting, so it reports `composeFailed` and — by design,
		// so a real failure never loses what was typed — leaves the words in the box. A reader
		// who takes that at face value and taps Send again would compose the same question a
		// second time. The pile also will not show the first one until some *other* refresh
		// happens to fire, which reads as the question having gone nowhere. Recorded as the
		// current behaviour of the same compose-then-refresh shape found in `ask/+page.svelte`,
		// not asserted as correct.
		mount(QuestionsPage);
		await screen.findByTestId('questions-composer');
		vi.mocked(listPile).mockRejectedValueOnce(new Error('indexeddb blocked'));

		await fireEvent.input(screen.getByTestId('questions-composer-text'), {
			target: { value: 'What was your first job?' }
		});
		await fireEvent.submit(screen.getByTestId('questions-composer'));

		expect(await screen.findByTestId('questions-composer-error')).toHaveTextContent(
			strings.prompts.composeFailed
		);
		const box = screen.getByTestId('questions-composer-text') as HTMLTextAreaElement;
		expect(box.value).toBe('What was your first job?');
		// The question is not shown yet — `refresh` threw before `questions = pile` ran — even
		// though `composePrompt` already wrote it.
		expect(screen.queryByTestId('question-row')).toBeNull();
	});

	it('offers the composer in first-person copy, since the journaler is writing about themselves', async () => {
		// The bug this covers: VariableHelper always showed third-person copy ("their husband or
		// wife") on this screen too, which is wrong here -- an elder composing their own question
		// is not writing about "them". `context` starts null and only becomes non-null once the
		// mount effect's `refresh()` resolves, so this also exercises that the voice sticks once
		// the helper actually mounts, not just when props are passed synchronously.
		mount(QuestionsPage);

		expect(await screen.findByText(strings.prompts.variableHelperTitleSelf)).toBeInTheDocument();
		expect(screen.getByText(strings.prompts.variableHometownSelf)).toBeInTheDocument();
		expect(screen.queryByText(strings.prompts.variableHelperTitle)).toBeNull();
		expect(screen.queryByText(strings.prompts.variableHometown)).toBeNull();
	});

	it('marks a privately-asked question and leaves a public one alone', async () => {
		await putPrompt(
			db,
			makePrompt({
				id: 'p-private',
				visibility: 'private',
				author_person_id: 'ruth',
				author_display_name: 'Ruth'
			})
		);
		await putPrompt(db, makePrompt({ id: 'p-public', visibility: 'public' }));

		mount(QuestionsPage);

		const notes = await screen.findAllByTestId('question-privacy-note');
		expect(notes).toHaveLength(1);
		expect(notes[0]).toHaveTextContent(strings.prompts.askedPrivately('Ruth'));
	});
});
