import { fireEvent, render as mount, screen, waitFor } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import TodaysQuestion from './TodaysQuestion.svelte';
import { drawPrompt } from '#lib/api/prompts.ts';
import { strings } from '#lib/strings.ts';
import { db } from '#lib/sync/db.ts';
import { engine } from '#lib/sync/engine.ts';
import { putPrompt } from '#lib/sync/mirror.ts';
import { makePrompt } from '#lib/sync/test-helpers.ts';

vi.mock('$app/paths', () => import('#lib/testing/appPaths.ts').then((m) => m.appPaths()));
vi.mock('$app/navigation', () => ({ goto: vi.fn() }));
vi.mock('#lib/sync/engine.ts', () => ({
	engine: { syncNow: vi.fn(() => Promise.resolve()), subscribe: vi.fn(() => () => {}) }
}));
vi.mock('#lib/sync/api.ts', () => ({ syncPull: vi.fn(), syncPush: vi.fn() }));
vi.mock('#lib/api/prompts.ts', () => ({ drawPrompt: vi.fn() }));

const JOURNAL = 'journal-1';

describe('TodaysQuestion also-asked note', () => {
	beforeEach(async () => {
		vi.clearAllMocks();
		await db.prompts.clear();
		await db.meta.clear();
	});

	it('names the other recipients under the question', async () => {
		await putPrompt(
			db,
			makePrompt({
				id: 'p-1',
				journal_id: JOURNAL,
				state: 'offered',
				also_asked_names: ['Grandpa']
			})
		);

		mount(TodaysQuestion, { journalId: JOURNAL });

		expect(await screen.findByTestId('todays-question-also-asked')).toHaveTextContent(
			'Grandpa was asked this too.'
		);
	});

	it('stays silent without other recipients', async () => {
		await putPrompt(
			db,
			makePrompt({ id: 'p-1', journal_id: JOURNAL, state: 'offered', also_asked_names: null })
		);

		mount(TodaysQuestion, { journalId: JOURNAL });

		await screen.findByTestId('todays-question-text');
		expect(screen.queryByTestId('todays-question-also-asked')).toBeNull();
	});
});

describe('TodaysQuestion busy states', () => {
	const offered = (id: string, text: string) =>
		makePrompt({ id, journal_id: JOURNAL, state: 'offered', rendered_text: text });
	const button = (name: string) => screen.getByTestId(`todays-question-${name}`);
	const hold = () => {
		let release!: () => void;
		let fail!: () => void;
		const held = new Promise<void>((resolve, reject) => {
			release = () => resolve();
			fail = () => reject(new Error('offline'));
		});
		return { held, release, fail };
	};

	beforeEach(async () => {
		vi.resetAllMocks();
		vi.mocked(engine.syncNow).mockResolvedValue(undefined);
		vi.mocked(engine.subscribe).mockReturnValue(() => {});
		await db.prompts.clear();
		await db.outbox.clear();
		await db.meta.clear();
	});

	it('different question marks only the pressed button', async () => {
		await putPrompt(db, offered('p-1', 'First?'));
		const { held, release } = hold();
		vi.mocked(drawPrompt).mockImplementation(async () => {
			await held;
			return offered('p-1', 'First?');
		});
		mount(TodaysQuestion, { journalId: JOURNAL });
		await screen.findByTestId('todays-question-text');

		await fireEvent.click(button('shuffle'));

		expect(button('shuffle')).toHaveAttribute('data-busy');
		expect(button('shuffle')).toHaveTextContent(strings.busy.findingQuestion);
		for (const other of ['skip', 'snooze']) {
			expect(button(other)).toBeDisabled();
			expect(button(other)).not.toHaveAttribute('data-busy');
		}

		release();
		await waitFor(() => expect(button('shuffle')).toBeEnabled());
		expect(document.querySelector('[data-busy]')).toBeNull();
	});

	it('skip stays busy until the next question is ready', async () => {
		await putPrompt(db, offered('p-1', 'First?'));
		const { held, release } = hold();
		vi.mocked(engine.syncNow).mockImplementation(async () => {
			await held;
			await db.outbox.clear();
		});
		vi.mocked(drawPrompt).mockResolvedValue(offered('p-2', 'Second?'));
		mount(TodaysQuestion, { journalId: JOURNAL });
		await screen.findByTestId('todays-question-text');

		await fireEvent.click(button('skip'));
		await waitFor(() => expect(button('skip')).toHaveAttribute('data-busy'));

		release();
		await waitFor(() =>
			expect(screen.getByTestId('todays-question-text')).toHaveTextContent('Second?')
		);
		await waitFor(() => expect(document.querySelector('[data-busy]')).toBeNull());
	});

	it('a failed draw stops being busy', async () => {
		await putPrompt(db, offered('p-1', 'First?'));
		vi.mocked(drawPrompt).mockRejectedValue(new Error('offline'));
		mount(TodaysQuestion, { journalId: JOURNAL });
		await screen.findByTestId('todays-question-text');

		await fireEvent.click(button('shuffle'));

		await waitFor(() => expect(button('shuffle')).toBeEnabled());
		expect(screen.getByTestId('todays-question-text')).toHaveTextContent('First?');
		expect(document.querySelector('[data-busy]')).toBeNull();
	});

	it('the first draw says it is looking', async () => {
		const { held, fail } = hold();
		vi.mocked(drawPrompt).mockImplementation(async () => {
			await held;
			return offered('p-1', 'First?');
		});
		mount(TodaysQuestion, { journalId: JOURNAL });

		expect(await screen.findByTestId('todays-question-loading')).toBeVisible();

		fail();
		expect(await screen.findByTestId('todays-question-empty')).toBeEnabled();
		expect(screen.queryByTestId('todays-question-loading')).toBeNull();
	});
});

describe('TodaysQuestion busy states, other controls', () => {
	beforeEach(async () => {
		vi.resetAllMocks();
		vi.mocked(engine.subscribe).mockReturnValue(() => {});
		await db.prompts.clear();
		await db.outbox.clear();
		await db.meta.clear();
		vi.mocked(engine.syncNow).mockImplementation(async () => {
			await db.outbox.clear();
		});
	});

	it('save for later marks only its button, and the next question frees them all', async () => {
		await putPrompt(
			db,
			makePrompt({ id: 'p-1', journal_id: JOURNAL, state: 'offered', rendered_text: 'First?' })
		);
		let release!: (drawn: ReturnType<typeof makePrompt>) => void;
		vi.mocked(drawPrompt).mockReturnValue(new Promise((resolve) => (release = resolve)));
		mount(TodaysQuestion, { journalId: JOURNAL });
		await screen.findByTestId('todays-question-text');
		const snooze = screen.getByTestId('todays-question-snooze');

		await fireEvent.click(snooze);
		await waitFor(() => expect(drawPrompt).toHaveBeenCalled());

		expect(snooze).toHaveTextContent(strings.busy.saving);
		expect(document.querySelectorAll('[data-busy]')).toHaveLength(1);
		expect(snooze).toHaveAttribute('data-busy');

		release(
			makePrompt({ id: 'p-2', journal_id: JOURNAL, state: 'offered', rendered_text: 'Second?' })
		);
		await waitFor(() => expect(snooze).toBeEnabled());
		expect(screen.getByTestId('todays-question-text')).toHaveTextContent('Second?');
		expect(screen.getByTestId('todays-question-skip')).toBeEnabled();
		expect(document.querySelector('[data-busy]')).toBeNull();
	});

	it.each(['skip', 'snooze'])(
		'%s leaves the quiet empty card, not the dismissed question, when the next draw fails',
		async (control) => {
			await putPrompt(
				db,
				makePrompt({ id: 'p-1', journal_id: JOURNAL, state: 'offered', rendered_text: 'First?' })
			);
			let fail!: (reason: Error) => void;
			vi.mocked(drawPrompt).mockReturnValue(new Promise((_, reject) => (fail = reject)));
			mount(TodaysQuestion, { journalId: JOURNAL });
			await screen.findByTestId('todays-question-text');

			await fireEvent.click(screen.getByTestId(`todays-question-${control}`));
			await waitFor(() => expect(drawPrompt).toHaveBeenCalled());
			// Until the draw settles, the pressed button stays put and says it is working.
			expect(screen.getByTestId(`todays-question-${control}`)).toHaveAttribute('data-busy');

			fail(new Error('offline'));
			const empty = await screen.findByTestId('todays-question-empty');
			await waitFor(() => expect(empty).toBeEnabled());
			expect(empty).toHaveTextContent(strings.prompts.giveMeOne);
			expect(screen.queryByTestId('todays-question-text')).toBeNull();
			expect(screen.queryByTestId('todays-question-answer')).toBeNull();
			expect(screen.queryByRole('dialog')).toBeNull();
		}
	);

	it('a failed draw after skip shows a question a sync landed in the meantime', async () => {
		await putPrompt(
			db,
			makePrompt({ id: 'p-1', journal_id: JOURNAL, state: 'offered', rendered_text: 'First?' })
		);
		let fail!: (reason: Error) => void;
		vi.mocked(drawPrompt).mockReturnValue(new Promise((_, reject) => (fail = reject)));
		mount(TodaysQuestion, { journalId: JOURNAL });
		await screen.findByTestId('todays-question-text');

		await fireEvent.click(screen.getByTestId('todays-question-skip'));
		await waitFor(() => expect(drawPrompt).toHaveBeenCalled());
		// Mirror write only, no subscriber call: the failed draw itself has to read the mirror.
		await putPrompt(
			db,
			makePrompt({ id: 'p-2', journal_id: JOURNAL, state: 'offered', rendered_text: 'Second?' })
		);
		fail(new Error('offline'));

		await waitFor(() =>
			expect(screen.getByTestId('todays-question-text')).toHaveTextContent('Second?')
		);
		await waitFor(() => expect(screen.getByTestId('todays-question-skip')).toBeEnabled());
		expect(screen.queryByTestId('todays-question-empty')).toBeNull();
	});

	it('asking again from the empty card keeps the card and marks it busy', async () => {
		let fail!: (reason: Error) => void;
		vi.mocked(drawPrompt)
			.mockRejectedValueOnce(new Error('offline'))
			.mockReturnValueOnce(new Promise((_, reject) => (fail = reject)));
		mount(TodaysQuestion, { journalId: JOURNAL });
		const empty = await screen.findByTestId('todays-question-empty');
		await waitFor(() => expect(empty).toBeEnabled());

		await fireEvent.click(empty);

		expect(empty).toBeDisabled();
		expect(empty).toHaveAttribute('data-busy');
		expect(empty).toHaveTextContent(strings.busy.findingQuestion);
		expect(screen.queryByTestId('todays-question-loading')).toBeNull();

		fail(new Error('offline'));
		await waitFor(() => expect(empty).toBeEnabled());
		expect(empty).toHaveTextContent(strings.prompts.giveMeOne);
	});
});
