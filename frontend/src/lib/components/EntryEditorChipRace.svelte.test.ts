import { fireEvent, render as mount, screen } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import EntryEditor from '#lib/components/EntryEditor.svelte';
import { strings } from '#lib/strings.ts';
import { chipFor, type ChipState } from '#lib/sync/status.ts';
import { makeEntry } from '#lib/sync/test-helpers.ts';

vi.mock('#lib/sync/engine.ts', () => ({
	engine: { syncNow: vi.fn(() => Promise.resolve()), subscribe: vi.fn(() => () => {}) }
}));
vi.mock('#lib/sync/api.ts', () => ({ syncPull: vi.fn(), syncPush: vi.fn() }));
vi.mock('#lib/sync/status.ts', () => ({ chipFor: vi.fn() }));

beforeEach(() => {
	vi.clearAllMocks();
});

describe('the status chip is latest-wins', () => {
	it('a settle check that resolves after a keystroke does not overwrite "Saving…"', async () => {
		const stale: { resolve: (c: ChipState) => void } = { resolve: () => {} };
		vi.mocked(chipFor).mockImplementation((_id, typing) =>
			typing
				? Promise.resolve<ChipState>('pending')
				: new Promise<ChipState>((resolve) => {
						stale.resolve = resolve;
					})
		);
		const entry = makeEntry({ id: 'entry-race', title: 'T', body: 'Old body.' });
		mount(EntryEditor, { props: { entry, journalId: 'journal-1' } });
		// The mount-time settle check is now in flight and unresolved.
		await vi.waitFor(() => expect(chipFor).toHaveBeenCalledWith('entry-race', false));

		await fireEvent.input(screen.getByTestId('entry-body'), { target: { value: 'New body.' } });
		const status = screen.getByTestId('save-status');
		await vi.waitFor(() => expect(status).toHaveTextContent(strings.editor.savingPending));

		stale.resolve('shared');
		await new Promise((r) => setTimeout(r, 0));
		expect(status).toHaveTextContent(strings.editor.savingPending);
	});
});
