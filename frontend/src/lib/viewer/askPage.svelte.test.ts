import { fireEvent, render as mount, screen, waitFor } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import AskPage from '../../routes/(viewer)/ask/+page.svelte';
import { listAsks, type Ask } from '$lib/api/asks';
import { engine } from '$lib/sync/engine';
import type { MirrorPrompt } from '$lib/sync/db';
import { db } from '$lib/sync/db';
import { cachedJournals } from '$lib/sync/journals';
import { myAsks, publicQuestionsFor, putJournals, putPrompt } from '$lib/sync/mirror';
import { askQuestion } from '$lib/sync/prompts';
import { rememberAuth } from '$lib/sync/session';
import { makeEntry, makeJournal, makePrompt } from '$lib/sync/test-helpers';
import { strings } from '$lib/strings';

/**
 * Two things are on trial here. First, the journal a question reaches: it comes from the
 * `?about` entry when there is one, otherwise from the remembered selection — sending to the
 * wrong journal would deliver a question to the wrong person. Second, the no-leak rule: an
 * answer this person may not read must render as answered with nothing to open.
 */

vi.mock('$app/state', () => ({ page: { url: new URL('http://localhost/ask') } }));
vi.mock('$app/paths', () => ({
	resolve: (_path: string, params?: Record<string, string>) => `/read/${params?.id ?? ''}`
}));
vi.mock('$lib/sync/engine', () => ({
	engine: { syncNow: vi.fn(() => Promise.resolve()), subscribe: vi.fn(() => () => {}) }
}));
vi.mock('$lib/sync/api', () => ({ syncPull: vi.fn(), syncPush: vi.fn() }));
// Online-only, and offline is the ordinary case: rejected by default so every spec that does
// not opt in exercises the mirror-alone path.
vi.mock('$lib/api/asks', () => ({ listAsks: vi.fn(() => Promise.reject(new Error('offline'))) }));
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
vi.mock('$lib/sync/mirror', async (importOriginal) => {
	const actual = await importOriginal<typeof import('$lib/sync/mirror')>();
	return {
		...actual,
		myAsks: vi.fn(actual.myAsks),
		publicQuestionsFor: vi.fn(actual.publicQuestionsFor)
	};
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

function ask(overrides: Partial<Ask> = {}): Ask {
	return {
		id: 'p-1',
		journal_id: 'j-mary',
		journal_title: "Mary's journal",
		journaler_display_name: 'Mary',
		rendered_text: 'How did you two meet?',
		source: 'custom',
		state: 'pile',
		about_entry_id: null,
		answered: false,
		answer_entry_id: null,
		answer_entry_title: null,
		created_at: '2026-01-01T00:00:00Z',
		...overrides
	};
}

function asksPage(items: Ask[]): { items: Ask[]; has_more: boolean; next_offset: number | null } {
	return { items, has_more: false, next_offset: null };
}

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
		has_grants: true,
		default_surface: null
	});
}

async function seedAsked(overrides: Parameters<typeof makePrompt>[0] = {}): Promise<void> {
	await putPrompt(
		db,
		makePrompt({
			id: 'p-1',
			journal_id: 'j-mary',
			source: 'custom',
			author_person_id: VIEWER,
			author_display_name: 'Ruth',
			rendered_text: 'How did you two meet?',
			...overrides
		})
	);
}

async function typeQuestion(value: string): Promise<void> {
	await fireEvent.input(await screen.findByTestId('ask-composer-text'), { target: { value } });
}

describe('the ask screen', () => {
	beforeEach(async () => {
		vi.clearAllMocks();
		vi.mocked(listAsks).mockRejectedValue(new Error('offline'));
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
		// §19: one option is not a choice worth making somebody make.
		expect(screen.queryByTestId('ask-journal')).toBeNull();
	});

	it('honours the remembered journal over the first one, and offers the switch', async () => {
		localStorage.setItem('evertold.viewer.journal', 'j-alan');
		await seedViewer();
		await putJournals(db, [MARY, ALAN]);

		mount(AskPage);

		expect(await screen.findByLabelText(strings.viewer.askLabel('Alan'))).toBeInTheDocument();
		expect(screen.getByTestId('ask-journal')).toBeInTheDocument();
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
				'public'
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

	it('drops a bookmarked ?about when the reader switches to a different journal', async () => {
		// The picker lets the reader change journals after the page decided which one the `?about`
		// belongs to. The follow-up context belongs to Mary's story, so once the question is
		// addressed to Alan it must go as a free-standing one — Alan cannot see Mary's entry.
		await seedViewer();
		await putJournals(db, [MARY, ALAN]);
		await db.entries.put({
			...makeEntry({ id: 'e1', journal_id: 'j-mary', title: 'The wedding' }),
			is_deleted: 0,
			is_conflict: 0
		});
		await setUrl('?about=e1');

		mount(AskPage);
		await screen.findByLabelText(strings.viewer.askLabel('Mary'));
		expect(screen.getByTestId('ask-about')).toBeInTheDocument();

		await fireEvent.change(screen.getByTestId('ask-journal'), { target: { value: 'j-alan' } });
		await screen.findByLabelText(strings.viewer.askLabel('Alan'));
		expect(screen.queryByTestId('ask-about')).toBeNull();

		await typeQuestion('Were you there too?');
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
		expect(vi.mocked(askQuestion)).toHaveBeenCalledWith('j-mary', VIEWER, 'Why?', null, 'public');
	});

	it('sends the chosen visibility, and resets to public after a send', async () => {
		await seedViewer();
		await putJournals(db, [MARY]);

		mount(AskPage);
		await fireEvent.click(await screen.findByTestId('ask-visibility-private'));
		await typeQuestion('Why?');
		await fireEvent.submit(screen.getByTestId('ask-composer'));

		await waitFor(() =>
			expect(vi.mocked(askQuestion)).toHaveBeenCalledWith('j-mary', VIEWER, 'Why?', null, 'private')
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

describe('questions you have asked', () => {
	beforeEach(async () => {
		vi.clearAllMocks();
		vi.mocked(listAsks).mockRejectedValue(new Error('offline'));
		vi.mocked(cachedJournals).mockImplementation(
			(await vi.importActual<typeof import('$lib/sync/journals')>('$lib/sync/journals'))
				.cachedJournals
		);
		vi.mocked(myAsks).mockImplementation(
			(await vi.importActual<typeof import('$lib/sync/mirror')>('$lib/sync/mirror')).myAsks
		);
		await db.entries.clear();
		await db.journals.clear();
		await db.prompts.clear();
		await db.outbox.clear();
		await db.meta.clear();
		localStorage.clear();
		await setUrl();
		await seedViewer();
		await putJournals(db, [MARY]);
	});

	it('teaches rather than reporting emptiness', async () => {
		mount(AskPage);

		expect(await screen.findByTestId('asks-empty')).toHaveTextContent(strings.viewer.asksEmpty);
	});

	it('lists a private answer without a link', async () => {
		// The server said "answered" and deliberately named no entry: the answer is not readable
		// by this person, and they must never be told one exists.
		await seedAsked({ state: 'answered' });
		vi.mocked(listAsks).mockResolvedValue(
			asksPage([ask({ id: 'p-1', state: 'answered', answered: false, answer_entry_id: null })])
		);

		mount(AskPage);

		const row = await screen.findByTestId('ask-row');
		expect(row).toHaveTextContent(strings.viewer.askAnswered('Mary'));
		expect(screen.queryByTestId('ask-row-open')).toBeNull();
		expect(row.querySelector('a')).toBeNull();
	});

	it('links a readable answer to the reading view', async () => {
		await seedAsked({ state: 'answered' });
		vi.mocked(listAsks).mockResolvedValue(
			asksPage([ask({ id: 'p-1', state: 'answered', answered: true, answer_entry_id: 'e7' })])
		);

		mount(AskPage);

		expect(await screen.findByTestId('ask-row-open')).toHaveAttribute('href', '/read/e7');
	});

	it('ignores has_more entirely: a page reporting more still renders exactly its own items', async () => {
		// Handoff risk area #4: this screen has no paging UI this phase and never reads
		// `has_more`, but coverage of `listAsks` succeeding with `has_more: true` didn't exist
		// anywhere — every success case in this file used the local `asksPage()` helper, which
		// hardcodes `has_more: false`. This exercises `has_more: true` directly.
		await seedAsked({ state: 'answered' });
		vi.mocked(listAsks).mockResolvedValue({
			items: [ask({ id: 'p-1', state: 'answered', answered: true, answer_entry_id: 'e7' })],
			has_more: true,
			next_offset: 1
		});

		mount(AskPage);

		expect(await screen.findByTestId('ask-row-open')).toHaveAttribute('href', '/read/e7');
		expect(screen.getAllByTestId('ask-row')).toHaveLength(1);
	});

	it('renders offline from the mirror alone', async () => {
		// `listAsks` rejects (the default here). Both rows must still appear, and the answered one
		// must not offer a link the mirror has no right to promise.
		await seedAsked({ id: 'p-1', state: 'pile', rendered_text: 'Still waiting?' });
		await seedAsked({ id: 'p-2', state: 'answered', rendered_text: 'Already answered?' });

		mount(AskPage);

		const rows = await screen.findAllByTestId('ask-row');
		expect(rows).toHaveLength(2);
		const statuses = screen.getAllByTestId('ask-row-status').map((node) => node.textContent);
		expect(statuses).toContain(strings.viewer.askWaiting);
		expect(statuses).toContain(strings.viewer.askAnswered('Mary'));
		expect(screen.queryByTestId('ask-row-open')).toBeNull();
	});

	it('shows a question the moment it is asked, before any push', async () => {
		mount(AskPage);
		await typeQuestion('Who else was there?');
		await fireEvent.submit(screen.getByTestId('ask-composer'));

		const row = await screen.findByTestId('ask-row');
		expect(row).toHaveTextContent('Who else was there?');
		expect(row).toHaveTextContent(strings.viewer.askWaiting);
	});

	it('a refresh failure right after a successful send is not the same as the send failing', async () => {
		// `send()` awaits `askQuestion` (which succeeds and sets `sent = true`) and then
		// `refreshAsked` (the re-read that repopulates the list). If the *second* half throws —
		// here, `myAsks` hitting a bad IndexedDB transaction — the whole `send()` call still
		// rejects, and `PromptComposer` cannot tell that from an actual send failure: it shows
		// `composeFailed` and leaves the words in the box (see `PromptComposer.svelte::submit` —
		// `text = ''` only runs on the non-throwing path). The question was, in fact, already
		// accepted: `askQuestion` had already returned and `sent` is already `true`. A reader
		// sees "Sent" and "Something went wrong" at once, and a retry with the box still full of
		// the same words would ask the same question twice. Recorded here as current behaviour,
		// not asserted as correct — see `docs/plan-notes.md` for the sibling defect this rhymes
		// with (a later step's failure being mistaken for the whole operation's failure).
		mount(AskPage);
		// Let the mount-time refresh (a real, succeeding `myAsks` call) settle before arranging
		// the failure — it is specifically the *post-send* refresh that must reject here.
		await screen.findByTestId('ask-composer');
		vi.mocked(myAsks).mockRejectedValueOnce(new Error('indexeddb blocked'));

		await typeQuestion('Who else was there?');
		await fireEvent.submit(screen.getByTestId('ask-composer'));

		expect(await screen.findByTestId('ask-composer-error')).toHaveTextContent(
			strings.prompts.composeFailed
		);
		// `sent` was already flipped before the throw, so the page's own success line renders
		// too — simultaneously with the composer's failure line above.
		expect(screen.getByTestId('ask-status')).toHaveTextContent(strings.viewer.askSent);
		// The words were not cleared, even though `askQuestion` already succeeded.
		const box = screen.getByTestId('ask-composer-text') as HTMLTextAreaElement;
		expect(box.value).toBe('Who else was there?');
	});
});

describe('what the family is already waiting on', () => {
	beforeEach(async () => {
		vi.clearAllMocks();
		vi.mocked(listAsks).mockRejectedValue(new Error('offline'));
		vi.mocked(cachedJournals).mockImplementation(
			(await vi.importActual<typeof import('$lib/sync/journals')>('$lib/sync/journals'))
				.cachedJournals
		);
		vi.mocked(publicQuestionsFor).mockImplementation(
			(await vi.importActual<typeof import('$lib/sync/mirror')>('$lib/sync/mirror'))
				.publicQuestionsFor
		);
		await db.entries.clear();
		await db.journals.clear();
		await db.prompts.clear();
		await db.outbox.clear();
		await db.meta.clear();
		localStorage.clear();
		await setUrl();
		await seedViewer();
	});

	async function seedFamilyQuestion(
		overrides: Parameters<typeof makePrompt>[0] = {}
	): Promise<void> {
		await putPrompt(
			db,
			makePrompt({
				id: 'fam-1',
				journal_id: 'j-mary',
				visibility: 'public',
				author_person_id: 'alan',
				author_display_name: 'Alan',
				rendered_text: 'Were you there too?',
				...overrides
			})
		);
	}

	it('lists what the family is waiting on', async () => {
		await putJournals(db, [MARY]);
		await seedFamilyQuestion({ id: 'fam-1', rendered_text: 'Were you there too?' });
		await seedFamilyQuestion({ id: 'fam-2', rendered_text: 'What was the weather like?' });

		mount(AskPage);

		expect(await screen.findAllByTestId('family-question')).toHaveLength(2);
	});

	it('re-reads when the journal switcher changes', async () => {
		// Dexie has no insertion order to fall back on — `cachedJournals()` returns rows by
		// primary key, so without a remembered selection the picker would default to whichever
		// id sorts first rather than Mary. Remembering Mary explicitly is what makes this test
		// about the switch, not about which id happens to sort lower.
		localStorage.setItem('evertold.viewer.journal', 'j-mary');
		await putJournals(db, [MARY, ALAN]);
		await seedFamilyQuestion({
			id: 'fam-mary',
			journal_id: 'j-mary',
			rendered_text: "Mary's question"
		});
		await putPrompt(
			db,
			makePrompt({
				id: 'fam-alan',
				journal_id: 'j-alan',
				visibility: 'public',
				author_person_id: 'someone',
				author_display_name: 'Someone',
				rendered_text: "Alan's question"
			})
		);

		mount(AskPage);
		expect(await screen.findByTestId('family-question')).toHaveTextContent("Mary's question");

		await fireEvent.change(screen.getByTestId('ask-journal'), { target: { value: 'j-alan' } });

		// `findByTestId` alone would resolve against the row already on screen before the async
		// re-read lands — `family-question` never disappears, it just changes content — so this
		// waits for the new text specifically rather than for the testid to merely exist.
		await waitFor(() =>
			expect(screen.getByTestId('family-question')).toHaveTextContent("Alan's question")
		);
	});

	it('shows nothing when nobody has asked anything at all', async () => {
		await putJournals(db, [MARY]);

		mount(AskPage);

		await screen.findByTestId('ask-composer');
		expect(screen.queryByTestId('family-waiting')).toBeNull();
	});

	it('shows the none-waiting line once the reader has asked something, even with nothing waiting', async () => {
		await putJournals(db, [MARY]);
		await seedAsked({ id: 'mine-1', rendered_text: 'My own question' });

		mount(AskPage);

		expect(await screen.findByTestId('family-waiting')).toHaveTextContent(
			strings.viewer.familyQuestionsNoneWaiting
		);
		expect(screen.queryByTestId('family-question')).toBeNull();
	});

	it("excludes the reader's own question from the family list", async () => {
		await putJournals(db, [MARY]);
		await seedFamilyQuestion({ author_person_id: VIEWER, author_display_name: 'Ruth' });

		mount(AskPage);

		await screen.findByTestId('ask-composer');
		expect(screen.queryByTestId('family-question')).toBeNull();
	});

	it('a rapid double switch is immune to the first, slower read landing after the second', async () => {
		// Handoff risk area #2, named directly: "`refreshAsked` closes over `journalId` read at
		// call time, not at schedule time; a rapid double-switch of the journal picker before the
		// first `refreshAsked` resolves is a plausible race not directly tested." `refreshAsked`
		// carries a `refreshToken` for exactly this: each call bumps it before awaiting and checks
		// it still matches before writing `familyWaiting`, so a call whose result is superseded by
		// a later call — even one that resolves first — is dropped rather than allowed to clobber.
		localStorage.setItem('evertold.viewer.journal', 'j-mary');
		await putJournals(db, [MARY, ALAN]);

		mount(AskPage);
		await screen.findByLabelText(strings.viewer.askLabel('Mary'));

		function row(id: string, text: string): MirrorPrompt {
			return {
				...makePrompt({
					id,
					author_person_id: 'someone',
					author_display_name: 'Someone',
					rendered_text: text
				}),
				is_deleted: 0
			};
		}
		let releaseForAlan: ((rows: MirrorPrompt[]) => void) | undefined;
		let releaseForMary: ((rows: MirrorPrompt[]) => void) | undefined;
		vi.mocked(publicQuestionsFor).mockImplementation(
			(_db, target) =>
				new Promise((resolve) => {
					if (target === 'j-alan') releaseForAlan = resolve;
					else releaseForMary = resolve;
				})
		);

		const picker = screen.getByTestId('ask-journal');
		// Switch to Alan, then immediately back to Mary — both `choose()` calls run synchronously,
		// one after the other, well before either `refreshAsked` promise has a chance to settle.
		await fireEvent.change(picker, { target: { value: 'j-alan' } });
		await fireEvent.change(picker, { target: { value: 'j-mary' } });

		expect(await screen.findByLabelText(strings.viewer.askLabel('Mary'))).toBeInTheDocument();

		// The later, correctly-targeted (Mary) read resolves first.
		releaseForMary?.([row('mary-q', "Mary's own waiting question")]);
		await waitFor(() =>
			expect(screen.getByTestId('family-question')).toHaveTextContent("Mary's own waiting question")
		);

		// The earlier, Alan-targeted read then resolves — and must be dropped: `refreshToken` no
		// longer matches, so the list stays exactly as the later, Mary-targeted read left it.
		releaseForAlan?.([row('alan-q', "Alan's stale question")]);
		await new Promise((resolve) => setTimeout(resolve, 0));
		expect(screen.getByTestId('family-question')).toHaveTextContent("Mary's own waiting question");
		expect(
			screen.getByRole('heading', { name: strings.viewer.familyQuestionsWaiting('Mary') })
		).toBeInTheDocument();
	});
	it('an answer that lands in a background sync reaches the list without a reload', async () => {
		// The mount read races the pull the boot has just fired and usually wins, so a question
		// answered a second ago is still "waiting" in the mirror this screen read. Saying "still
		// waiting" under a question that has been answered is the one thing this list must not do.
		const listeners: Array<(state: 'idle' | 'syncing' | 'offline') => void> = [];
		vi.mocked(engine.subscribe).mockImplementation((listener) => {
			listeners.push(listener);
			return () => {};
		});
		await seedViewer();
		await putJournals(db, [MARY]);
		await seedAsked({ state: 'pile' });

		mount(AskPage);
		expect(await screen.findByTestId('ask-row-status')).toHaveTextContent(
			strings.viewer.askWaiting
		);

		await seedAsked({ state: 'answered' });
		listeners.forEach((listener) => listener('idle'));

		await waitFor(() =>
			expect(screen.getByTestId('ask-row-status')).toHaveTextContent(
				strings.viewer.askAnswered('Mary')
			)
		);
	});
});
