import { render as mount, screen, waitFor } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import ReadPage from '../../routes/(viewer)/read/[id]/+page.svelte';
import type { MirrorPrompt } from '#lib/sync/db.ts';
import { db } from '#lib/sync/db.ts';
import { engine } from '#lib/sync/engine.ts';
import { cachedJournal } from '#lib/sync/journals.ts';
import { publicQuestionsAbout, putEntry, putJournals, putPrompt } from '#lib/sync/mirror.ts';
import { rememberAuth } from '#lib/sync/session.ts';
import { makeEntry, makeJournal, makePrompt } from '#lib/sync/test-helpers.ts';
import { strings } from '#lib/strings.ts';

/**
 * The family's public questions on a story: mirror-only, above Ask, and silent when nobody but
 * the reader has asked — `sync/mirror/publicQuestions.test.ts` and `publicQuestions.test.ts` cover the reader and the
 * display module in isolation; this file is the wiring on the page itself.
 */

vi.mock('$app/state', () => ({
	page: { params: { id: 'entry-1' }, url: new URL('http://localhost/read/entry-1') }
}));
vi.mock('$app/paths', () => import('#lib/testing/appPaths.ts').then((m) => m.appPaths()));
vi.mock('#lib/sync/engine.ts', () => ({
	engine: { syncNow: vi.fn(() => Promise.resolve()), subscribe: vi.fn(() => () => {}) }
}));
vi.mock('#lib/sync/api.ts', () => ({ syncPull: vi.fn(), syncPush: vi.fn() }));
vi.mock('#lib/sync/journals.ts', async (importOriginal) => {
	const actual = await importOriginal<typeof import('#lib/sync/journals.ts')>();
	return { ...actual, cachedJournal: vi.fn(actual.cachedJournal) };
});
vi.mock('#lib/sync/mirror.ts', async (importOriginal) => {
	const actual = await importOriginal<typeof import('#lib/sync/mirror.ts')>();
	return { ...actual, publicQuestionsAbout: vi.fn(actual.publicQuestionsAbout) };
});

const MARY = makeJournal({
	id: 'j-mary',
	journaler_person_id: 'mary',
	journaler_display_name: 'Mary'
});
const READER = 'ruth';

async function seedReader(): Promise<void> {
	await rememberAuth(db, {
		status: { setup_complete: true, signed_in: true },
		person_id: READER,
		journal_id: null,
		is_steward: false,
		display_name: 'Ruth',
		has_grants: true,
		default_surface: null
	});
}

describe('the story page — family questions', () => {
	beforeEach(async () => {
		vi.clearAllMocks();
		vi.mocked(cachedJournal).mockImplementation(
			(await vi.importActual<typeof import('#lib/sync/journals.ts')>('#lib/sync/journals.ts'))
				.cachedJournal
		);
		vi.mocked(publicQuestionsAbout).mockImplementation(
			(await vi.importActual<typeof import('#lib/sync/mirror.ts')>('#lib/sync/mirror.ts'))
				.publicQuestionsAbout
		);
		await db.entries.clear();
		await db.journals.clear();
		await db.prompts.clear();
		await db.outbox.clear();
		await db.meta.clear();
		await putJournals(db, [MARY]);
		await putEntry(db, makeEntry({ id: 'entry-1', journal_id: 'j-mary' }));
		await seedReader();
	});

	it("lists the family's public questions", async () => {
		await putPrompt(
			db,
			makePrompt({
				id: 'p-1',
				journal_id: 'j-mary',
				about_entry_id: 'entry-1',
				visibility: 'public',
				author_person_id: 'someone-else',
				author_display_name: 'Alan',
				rendered_text: 'Were you there too?'
			})
		);
		await putPrompt(
			db,
			makePrompt({
				id: 'p-2',
				journal_id: 'j-mary',
				about_entry_id: 'entry-1',
				visibility: 'public',
				author_person_id: 'yet-another',
				author_display_name: 'Jill',
				rendered_text: 'What was the weather like?'
			})
		);

		mount(ReadPage);

		expect(await screen.findAllByTestId('family-question')).toHaveLength(2);
	});

	it('renders nothing when nobody else asked', async () => {
		await putPrompt(
			db,
			makePrompt({
				id: 'p-mine',
				journal_id: 'j-mary',
				about_entry_id: 'entry-1',
				visibility: 'public',
				author_person_id: READER,
				author_display_name: 'Ruth'
			})
		);

		mount(ReadPage);

		await screen.findByTestId('viewer-entry-read');
		expect(screen.queryByTestId('family-questions')).toBeNull();
	});

	it("never shows the writer's badge, even on a draft", async () => {
		await putEntry(db, makeEntry({ id: 'entry-1', journal_id: 'j-mary', status: 'draft' }));

		mount(ReadPage);

		await screen.findByTestId('viewer-entry-read');
		expect(screen.queryByTestId('badge-draft')).toBeNull();
	});

	it('sits above Ask', async () => {
		await putPrompt(
			db,
			makePrompt({
				id: 'p-1',
				journal_id: 'j-mary',
				about_entry_id: 'entry-1',
				visibility: 'public',
				author_person_id: 'someone-else',
				author_display_name: 'Alan'
			})
		);

		mount(ReadPage);

		await screen.findByTestId('family-questions');
		const article = screen.getByTestId('viewer-entry-read');
		const familySection = screen.getByTestId('family-questions');
		const askButton = screen.getByTestId('viewer-entry-ask');
		const position = familySection.compareDocumentPosition(askButton);
		expect(article.contains(familySection)).toBe(true);
		expect(position & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
	});

	it('refreshes on a sync tick', async () => {
		// `engine.subscribe` has more than one caller on this page — `ReactionSentences` (always
		// mounted once `entry` is set) and `ReactionBar` (once `canAsk` is true) each register
		// their own listener too, so a mock that captures only the *last* registration can end up
		// holding one of theirs instead of the page's own, silently testing nothing. A real sync
		// tick notifies every subscriber, not just the last one to register — so the fake here
		// does the same, and stays correct regardless of how many other components subscribe.
		const listeners: Array<(state: 'idle' | 'syncing' | 'offline') => void> = [];
		vi.mocked(engine.subscribe).mockImplementation((listener) => {
			listeners.push(listener);
			return () => {};
		});
		function tick(state: 'idle' | 'syncing' | 'offline'): void {
			listeners.forEach((listener) => listener(state));
		}

		mount(ReadPage);
		await screen.findByTestId('viewer-entry-read');
		expect(screen.queryByTestId('family-question')).toBeNull();

		await putPrompt(
			db,
			makePrompt({
				id: 'p-late',
				journal_id: 'j-mary',
				about_entry_id: 'entry-1',
				visibility: 'public',
				author_person_id: 'someone-else',
				author_display_name: 'Alan',
				rendered_text: 'Anything else?'
			})
		);
		tick('idle');

		expect(await screen.findByTestId('family-question')).toHaveTextContent('Anything else?');
	});

	it('names the asker above the question', async () => {
		await putPrompt(
			db,
			makePrompt({
				id: 'p-1',
				journal_id: 'j-mary',
				about_entry_id: 'entry-1',
				visibility: 'public',
				author_person_id: 'someone-else',
				author_display_name: 'Alan',
				rendered_text: 'Were you there too?'
			})
		);

		mount(ReadPage);

		const question = await screen.findByTestId('family-question');
		expect(question).toHaveTextContent(strings.viewer.familyQuestionAsker('Alan'));
	});

	it('falls back to the unknown-asker line when no name reached this device', async () => {
		await putPrompt(
			db,
			makePrompt({
				id: 'p-1',
				journal_id: 'j-mary',
				about_entry_id: 'entry-1',
				visibility: 'public',
				author_person_id: 'someone-else',
				author_display_name: null,
				rendered_text: 'Were you there too?'
			})
		);

		mount(ReadPage);

		const question = await screen.findByTestId('family-question');
		expect(question).toHaveTextContent(strings.viewer.familyQuestionAskerUnknown);
	});

	// Handoff risk area #3 named this directly: "only one test exercises `engine.subscribe`'s
	// refresh ... concurrent/rapid sync ticks while a request is in flight aren't covered." The
	// two tests below fill that gap. Both named real races in the QA report; both are now fixed
	// (the subscribe callback is gated on `personId !== null`, and `refreshFamilyAsked` carries
	// a `refreshToken`), so these pin the corrected behaviour.

	it('a sync tick landing before the initial load finishes never echoes the reader’s own question', async () => {
		// `entry` is assigned synchronously before `await Promise.all([cachedJournal(...),
		// readAuth(db)])` resolves, so there is a real window where `personId` is still `null`.
		// The subscribe callback checks `personId !== null` before calling `refreshFamilyAsked` at
		// all, so a tick landing in that window must be a no-op — never a call with `reader: null`
		// that would defeat `publicQuestionsAbout`'s self-exclusion.
		const realCachedJournal = (
			await vi.importActual<typeof import('#lib/sync/journals.ts')>('#lib/sync/journals.ts')
		).cachedJournal;
		let releaseJournal: (() => void) | undefined;
		vi.mocked(cachedJournal).mockImplementation(
			(journalId) =>
				new Promise((resolve) => {
					releaseJournal = () => resolve(realCachedJournal(journalId));
				})
		);
		// Same reasoning as `refreshes on a sync tick` above: `engine.subscribe` has more than
		// one caller on this page, so a fake sync tick must notify every registered listener,
		// not just whichever one happened to register last.
		const listeners: Array<(state: 'idle' | 'syncing' | 'offline') => void> = [];
		vi.mocked(engine.subscribe).mockImplementation((listener) => {
			listeners.push(listener);
			return () => {};
		});
		await putPrompt(
			db,
			makePrompt({
				id: 'p-mine',
				journal_id: 'j-mary',
				about_entry_id: 'entry-1',
				visibility: 'public',
				author_person_id: READER,
				author_display_name: 'Ruth',
				rendered_text: 'My own question'
			})
		);

		mount(ReadPage);
		await waitFor(() => expect(cachedJournal).toHaveBeenCalled());
		listeners.forEach((listener) => listener('idle'));

		// Still nothing — `personId` has not resolved yet, so the tick above was dropped before
		// it ever called `refreshFamilyAsked`.
		await new Promise((resolve) => setTimeout(resolve, 0));
		expect(screen.queryByTestId('family-questions')).toBeNull();

		releaseJournal?.();

		// The initial load's own call now runs with the correct `personId`, excludes the reader's
		// own question, and the section stays absent throughout.
		await screen.findByTestId('viewer-entry-ask');
		expect(screen.queryByTestId('family-questions')).toBeNull();
	});

	it('an earlier, slower sync tick cannot clobber a later, faster one', async () => {
		// Two sync ticks fire in quick succession (e.g. two pull pages landing back to back).
		// `refreshFamilyAsked` carries a `refreshToken`: each call bumps it before awaiting and
		// checks it still matches before writing `familyAsked`, so the first tick's stale result
		// must be dropped once the second tick's fresher call has been issued — regardless of
		// which one's promise happens to resolve first.
		function row(id: string, text: string): MirrorPrompt {
			return {
				...makePrompt({
					id,
					journal_id: 'j-mary',
					about_entry_id: 'entry-1',
					visibility: 'public',
					author_person_id: 'someone-else',
					author_display_name: 'Alan',
					rendered_text: text
				}),
				is_deleted: 0
			};
		}
		// Same reasoning as the two tests above: broadcast to every registered listener rather
		// than trusting whichever one happened to register last.
		const listeners: Array<(state: 'idle' | 'syncing' | 'offline') => void> = [];
		vi.mocked(engine.subscribe).mockImplementation((listener) => {
			listeners.push(listener);
			return () => {};
		});

		mount(ReadPage);
		// Not `viewer-entry-read` — that appears the moment `entry` is set, before the load
		// effect's own `Promise.all` (and therefore `personId`) has resolved. `viewer-entry-ask`
		// needs `personId !== null` too (`canAsk`), so waiting for it is what guarantees the
		// subscribe callback's own `personId !== null` gate is already open before the ticks fire
		// — otherwise this test would be exercising that gate, not the token guard it targets.
		await screen.findByTestId('viewer-entry-ask');

		let releaseFirst: ((rows: MirrorPrompt[]) => void) | undefined;
		let releaseSecond: ((rows: MirrorPrompt[]) => void) | undefined;
		let call = 0;
		vi.mocked(publicQuestionsAbout).mockImplementation(
			() =>
				new Promise((resolve) => {
					call += 1;
					if (call === 1) releaseFirst = resolve;
					else releaseSecond = resolve;
				})
		);

		listeners.forEach((listener) => listener('idle')); // tick #1: about to return one stale row
		listeners.forEach((listener) => listener('idle')); // tick #2: about to return two fresh rows

		// The second, later-issued tick resolves first with the fresher two-row result.
		releaseSecond?.([row('old', 'Old question'), row('new', 'New question')]);
		await waitFor(() => expect(screen.getAllByTestId('family-question')).toHaveLength(2));

		// The first, earlier-issued tick then resolves, still carrying its one-row snapshot — and
		// must be dropped: its token no longer matches, so the fresher two-row state stands.
		releaseFirst?.([row('old', 'Old question')]);
		await new Promise((resolve) => setTimeout(resolve, 0));
		expect(screen.getAllByTestId('family-question')).toHaveLength(2);
	});
});
