import { render as mount, screen, waitFor } from '@testing-library/svelte';
import { tick } from 'svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import AskPage from '../../../routes/(viewer)/ask/+page.svelte';
import { engine } from '#lib/sync/engine.ts';
import type { MirrorPrompt } from '#lib/sync/db.ts';
import { db } from '#lib/sync/db.ts';
import { publicQuestionsFor, putJournals, putPrompt } from '#lib/sync/mirror.ts';
import { makePrompt } from '#lib/sync/test-helpers.ts';
import { strings } from '#lib/strings.ts';
import { selectedJournal } from '#lib/viewer/selectedJournal.svelte.ts';
import { ALAN, MARY, resetAskPage, seedAsked, seedViewer, setUrl, VIEWER } from './helpers';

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

describe('what the family is already waiting on', () => {
	beforeEach(async () => {
		await resetAskPage();
		vi.mocked(publicQuestionsFor).mockImplementation(
			(await vi.importActual<typeof import('#lib/sync/mirror.ts')>('#lib/sync/mirror.ts'))
				.publicQuestionsFor
		);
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

		// What the shell's header switcher does — this screen has no picker of its own.
		selectedJournal.choose('j-alan');
		await tick();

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

		// Switch to Alan, then immediately back to Mary — the second lands well before the first
		// `refreshAsked` promise has any chance to settle. `tick()` between them is what makes
		// this a race at all: the selection effect coalesces changes inside one flush, so without
		// it the Alan read would never be issued and there would be nothing to arrive late.
		selectedJournal.choose('j-alan');
		await tick();
		selectedJournal.choose('j-mary');
		await tick();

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
