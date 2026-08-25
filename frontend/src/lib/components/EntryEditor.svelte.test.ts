import { fireEvent, render as mount, screen } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import EntryEditor from '$lib/components/EntryEditor.svelte';
import { db } from '$lib/sync/db';
import { makePrompt } from '$lib/sync/test-helpers';

/**
 * The audience notice on the composer must be right from the first keystroke and must never
 * gate the primary Save action -- see `journaler/answerAudience.ts`. Asserted against the real
 * mirror and outbox, same reasoning as `FactForm.svelte.test.ts`: only the engine is stubbed.
 */

vi.mock('$lib/sync/engine', () => ({
	engine: { syncNow: vi.fn(() => Promise.resolve()), subscribe: vi.fn(() => () => {}) }
}));
vi.mock('$lib/sync/api', () => ({ syncPull: vi.fn(), syncPush: vi.fn() }));

const JOURNAL = 'journal-1';

beforeEach(async () => {
	vi.clearAllMocks();
	await db.entries.clear();
	await db.outbox.clear();
});

describe('the composer audience notice', () => {
	it('shows the notice above the widen control for a private question from somebody else', async () => {
		const answeredPrompt = {
			...makePrompt({ visibility: 'private', author_person_id: 'p2', author_display_name: 'Ruth' }),
			is_deleted: 0 as const
		};
		mount(EntryEditor, {
			props: { entry: null, journalId: JOURNAL, answeredPrompt, journalerPersonId: 'p1' }
		});

		await fireEvent.input(screen.getByTestId('entry-body'), {
			target: { value: 'Our secret answer' }
		});
		await fireEvent.blur(screen.getByTestId('entry-body'));

		await vi.waitFor(async () => expect(await db.entries.count()).toBe(1));
		await vi.waitFor(() =>
			expect(screen.getByTestId('answer-audience-notice')).toBeInTheDocument()
		);
		const notice = screen.getByTestId('answer-audience-notice');
		expect(notice).toHaveTextContent('Ruth');
		const toggle = await screen.findByTestId('visibility-toggle');
		expect(notice.compareDocumentPosition(toggle) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
	});

	it('shows no notice for a public question', () => {
		const answeredPrompt = {
			...makePrompt({ visibility: 'public', author_person_id: 'p2', author_display_name: 'Ruth' }),
			is_deleted: 0 as const
		};
		mount(EntryEditor, {
			props: { entry: null, journalId: JOURNAL, answeredPrompt, journalerPersonId: 'p1' }
		});

		expect(screen.queryByTestId('answer-audience-notice')).toBeNull();
	});
});

describe('createEntry payload', () => {
	it('omits visibility when the answer is open', async () => {
		const answeredPrompt = {
			...makePrompt({ visibility: 'public', author_person_id: 'p2', author_display_name: 'Ruth' }),
			is_deleted: 0 as const
		};
		mount(EntryEditor, {
			props: { entry: null, journalId: JOURNAL, answeredPrompt, journalerPersonId: 'p1' }
		});

		await fireEvent.input(screen.getByTestId('entry-body'), {
			target: { value: 'A shared answer' }
		});
		await fireEvent.blur(screen.getByTestId('entry-body'));

		await vi.waitFor(async () => expect(await db.outbox.count()).toBeGreaterThan(0));
		const ops = await db.outbox.toArray();
		const created = ops.find((op) => op.action === 'create');
		expect(created).toBeDefined();
		expect(created && 'visibility' in created.payload).toBe(false);
	});

	it('sends explicit visibility "custom" when the answer is narrowed', async () => {
		const answeredPrompt = {
			...makePrompt({ visibility: 'private', author_person_id: 'p2', author_display_name: 'Ruth' }),
			is_deleted: 0 as const
		};
		mount(EntryEditor, {
			props: { entry: null, journalId: JOURNAL, answeredPrompt, journalerPersonId: 'p1' }
		});

		await fireEvent.input(screen.getByTestId('entry-body'), {
			target: { value: 'Our secret answer' }
		});
		await fireEvent.blur(screen.getByTestId('entry-body'));

		await vi.waitFor(async () => expect(await db.outbox.count()).toBeGreaterThan(0));
		const ops = await db.outbox.toArray();
		const created = ops.find((op) => op.action === 'create');
		expect(created).toBeDefined();
		expect(created?.payload.visibility).toBe('custom');
	});
});
