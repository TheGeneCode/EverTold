import { fireEvent, render as mount, screen, waitFor } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import AskPage from '../../../routes/(viewer)/ask/+page.svelte';
import { engine } from '#lib/sync/engine.ts';
import { db } from '#lib/sync/db.ts';
import { strings } from '#lib/strings.ts';
import { resetAskedList, seedAsked } from './helpers';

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

describe('changing a question you asked', () => {
	beforeEach(resetAskedList);

	it('a waiting row offers Change; an answered one does not', async () => {
		await seedAsked({ id: 'p-1', state: 'pile' });
		await seedAsked({ id: 'p-2', state: 'answered' });

		mount(AskPage);

		expect(await screen.findAllByTestId('ask-row')).toHaveLength(2);
		expect(screen.getAllByTestId('ask-row-change')).toHaveLength(1);
	});

	it('saving a change rewords the row and queues an update', async () => {
		await seedAsked({ id: 'p-1', state: 'pile', rendered_text: 'Old question?' });

		mount(AskPage);
		await fireEvent.click(await screen.findByTestId('ask-row-change'));
		await fireEvent.input(await screen.findByTestId('ask-row-edit-text'), {
			target: { value: 'New question?' }
		});
		await fireEvent.submit(screen.getByTestId('ask-row-edit'));

		await waitFor(() =>
			expect(screen.getByTestId('ask-row-text')).toHaveTextContent('New question?')
		);
		const ops = await db.outbox.toArray();
		expect(ops.some((op) => op.action === 'update' && op.entity_id === 'p-1')).toBe(true);
	});

	it('Keep it as it was closes the box without writing', async () => {
		await seedAsked({ id: 'p-1', state: 'pile', rendered_text: 'Original?' });

		mount(AskPage);
		await fireEvent.click(await screen.findByTestId('ask-row-change'));
		await fireEvent.input(await screen.findByTestId('ask-row-edit-text'), {
			target: { value: 'Discarded?' }
		});
		await fireEvent.click(screen.getByTestId('ask-row-keep'));

		expect(screen.getByTestId('ask-row-text')).toHaveTextContent('Original?');
		expect(screen.queryByTestId('ask-row-edit')).toBeNull();
		const ops = await db.outbox.toArray();
		expect(ops.some((op) => op.action === 'update')).toBe(false);
	});

	it('removing shows Undo, and Undo brings it back', async () => {
		await seedAsked({ id: 'p-1', state: 'pile', rendered_text: 'Take it back?' });

		mount(AskPage);
		await fireEvent.click(await screen.findByTestId('ask-row-change'));
		await fireEvent.click(await screen.findByTestId('ask-row-remove'));

		await waitFor(() => expect(screen.queryByTestId('ask-row')).toBeNull());
		expect(screen.getByTestId('ask-removed')).toHaveTextContent(strings.viewer.askRemoved);

		await fireEvent.click(screen.getByTestId('ask-removed-undo'));

		await waitFor(() => expect(screen.getByTestId('ask-row')).toBeInTheDocument());
		expect(screen.queryByTestId('ask-removed')).toBeNull();
	});

	it('the screen keeps one primary action while editing', async () => {
		await seedAsked({ id: 'p-1', state: 'pile' });

		mount(AskPage);
		await fireEvent.click(await screen.findByTestId('ask-row-change'));
		await screen.findByTestId('ask-row-edit');

		expect(document.querySelectorAll('[data-primary]')).toHaveLength(1);
	});

	it('closes the edit box itself if an answer lands while editing', async () => {
		// Handoff risk area #3: `AskRow`'s `open = $derived(editing && canChangeAsk(item))` is
		// meant to self-close if a background sync answers the question mid-edit — the server
		// would refuse the save anyway. Named in the handoff as "not directly covered by a
		// dedicated test".
		const listeners: Array<(state: 'idle' | 'syncing' | 'offline') => void> = [];
		vi.mocked(engine.subscribe).mockImplementation((listener) => {
			listeners.push(listener);
			return () => {};
		});
		await seedAsked({ id: 'p-1', state: 'pile', rendered_text: 'Still open?' });

		mount(AskPage);
		await fireEvent.click(await screen.findByTestId('ask-row-change'));
		await screen.findByTestId('ask-row-edit');

		await seedAsked({ id: 'p-1', state: 'answered', rendered_text: 'Still open?' });
		listeners.forEach((listener) => listener('idle'));

		await waitFor(() => expect(screen.queryByTestId('ask-row-edit')).toBeNull());
		expect(screen.getByTestId('ask-row-status')).toHaveTextContent(
			strings.viewer.askAnswered('Mary')
		);
		expect(screen.queryByTestId('ask-row-change')).toBeNull();
	});
});
