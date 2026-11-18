import { fireEvent, render as mount, screen } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import AskPage from '../../../routes/(viewer)/ask/+page.svelte';
import { listAsks } from '#lib/api/asks.ts';
import { myAsks } from '#lib/sync/mirror.ts';
import { strings } from '#lib/strings.ts';
import { ask, asksPage, resetAskedList, seedAsked, typeQuestion } from './helpers';

/**
 * On trial here: the no-leak rule. An answer this person may not read must render as answered
 * with nothing to open.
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

describe('questions you have asked', () => {
	beforeEach(resetAskedList);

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
