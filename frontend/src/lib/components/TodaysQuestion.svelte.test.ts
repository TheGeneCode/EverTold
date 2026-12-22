import { render as mount, screen } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import TodaysQuestion from './TodaysQuestion.svelte';
import { db } from '#lib/sync/db.ts';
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
