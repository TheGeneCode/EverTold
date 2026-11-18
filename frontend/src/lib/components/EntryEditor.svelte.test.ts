import { fireEvent, render as mount, screen } from '@testing-library/svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import EntryEditor from '#lib/components/EntryEditor.svelte';
import { STALL_AFTER_MS } from '#lib/journaler/saveAnnouncement.ts';
import { db } from '#lib/sync/db.ts';
import { engine } from '#lib/sync/engine.ts';
import { ack } from '#lib/sync/outbox.ts';
import { strings } from '#lib/strings.ts';
import { makeEntry, makePrompt } from '#lib/sync/test-helpers.ts';

/**
 * The audience notice on the composer must be right from the first keystroke and must never
 * gate the primary Save action -- see `journaler/answerAudience.ts`. Asserted against the real
 * mirror and outbox, same reasoning as `FactForm.svelte.test.ts`: only the engine is stubbed.
 */

vi.mock('#lib/sync/engine.ts', () => ({
	engine: { syncNow: vi.fn(() => Promise.resolve()), subscribe: vi.fn(() => () => {}) }
}));
vi.mock('#lib/sync/api.ts', () => ({ syncPull: vi.fn(), syncPush: vi.fn() }));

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

describe('the autosave announcement', () => {
	it('says nothing when an existing story is opened', async () => {
		const entry = makeEntry({ id: 'entry-existing', title: 'A title', body: 'Some old body.' });
		mount(EntryEditor, { props: { entry, journalId: JOURNAL } });

		// Give the chipFor(id, false) promise a chance to settle before asserting the silence.
		await vi.waitFor(() => expect(screen.getByTestId('save-status')).not.toHaveTextContent(''));
		expect(screen.getByTestId('save-announcement')).toHaveTextContent('');
	});

	it('announces once, not on every keystroke pause', async () => {
		// #lib/sync/engine is stubbed for this whole file (top of file), so `patchEntry`'s
		// `engine.syncNow()` is a no-op and the outbox item is never acked — the reachable
		// settled outcome here is "saved on this device", not "shared". The regression this
		// guards against (Findings #6) does not depend on which outcome it is: the point is
		// that re-settling at the SAME outcome writes nothing to the DOM.
		mount(EntryEditor, { props: { entry: null, journalId: JOURNAL } });

		await fireEvent.input(screen.getByTestId('entry-body'), {
			target: { value: 'First sentence.' }
		});
		await fireEvent.blur(screen.getByTestId('entry-body'));

		const region = screen.getByTestId('save-announcement');
		await vi.waitFor(() => expect(region).toHaveTextContent(strings.editor.announceSavedLocally));

		const mutations: MutationRecord[] = [];
		const observer = new MutationObserver((records) => mutations.push(...records));
		observer.observe(region, { childList: true, characterData: true, subtree: true });

		await fireEvent.input(screen.getByTestId('entry-body'), {
			target: { value: 'First sentence. Second sentence.' }
		});
		await fireEvent.blur(screen.getByTestId('entry-body'));

		await vi.waitFor(async () => expect(await db.outbox.count()).toBeGreaterThan(0));

		observer.disconnect();
		expect(mutations).toHaveLength(0);
		expect(region).toHaveTextContent(strings.editor.announceSavedLocally);
	});

	it('keeps the visible chip out of the screen reader while it still reads Saving…', async () => {
		mount(EntryEditor, { props: { entry: null, journalId: JOURNAL } });

		await fireEvent.input(screen.getByTestId('entry-body'), { target: { value: 'Typing now' } });

		const status = screen.getByTestId('save-status');
		await vi.waitFor(() => expect(status).toHaveTextContent(strings.editor.savingPending));
		expect(status).toHaveAttribute('aria-hidden', 'true');
		expect(status).not.toHaveAttribute('aria-live');

		const announcement = screen.getByTestId('save-announcement');
		expect(announcement).toHaveAttribute('role', 'status');
		expect(announcement).toHaveAttribute('aria-live', 'polite');
	});

	it('announces the shared outcome once the outbox item is actually acknowledged', async () => {
		// The component test above settles at "local" because nothing acks the outbox — see its
		// own comment. This test exercises the other reachable path: a real ack (what a landed
		// sync push does) flips `isPending` false, and `engine.subscribe`'s callback (line
		// 161-168 of EntryEditor.svelte) is what notices and re-asks `chipFor`. That effect has
		// no other coverage in this file, so this also closes that gap.
		mount(EntryEditor, { props: { entry: null, journalId: JOURNAL } });

		await fireEvent.input(screen.getByTestId('entry-body'), {
			target: { value: 'A shared story.' }
		});
		await fireEvent.blur(screen.getByTestId('entry-body'));

		const region = screen.getByTestId('save-announcement');
		await vi.waitFor(() => expect(region).toHaveTextContent(strings.editor.announceSavedLocally));

		// The editor's saveFn always runs `ensureEntryId` (a `create` op) followed by `patchEntry`
		// (an `update` op) even on the very first save, so two ops land for one entry — both must
		// clear before `isPending` reports false.
		const ops = await db.outbox.toArray();
		expect(ops.length).toBeGreaterThan(0);
		await ack(
			db,
			ops.map((op) => op.op_id)
		);

		// Only EntryEditor subscribes in this mounted tree (SaveBar/MemoryDatePicker do not),
		// so the last registered callback is unambiguously its own background-sync listener.
		const onSyncLanded = vi.mocked(engine.subscribe).mock.calls.at(-1)?.[0];
		expect(onSyncLanded).toBeDefined();
		onSyncLanded?.('idle');

		await vi.waitFor(() => expect(region).toHaveTextContent(strings.editor.announceShared));
	});

	describe('the stall timer', () => {
		beforeEach(() => {
			vi.useFakeTimers();
		});

		afterEach(() => {
			vi.useRealTimers();
		});

		it('announces a stalled save once STALL_AFTER_MS elapses, then holds silent', async () => {
			// Hang the mirror write so the save never settles. Left alone, the 1.2s debounce
			// resolves the save well before the 8s stall threshold and this path never fires.
			vi.spyOn(db.entries, 'put').mockReturnValueOnce(new Promise(() => {}) as never);

			mount(EntryEditor, { props: { entry: null, journalId: JOURNAL } });

			await fireEvent.input(screen.getByTestId('entry-body'), {
				target: { value: 'Typing for a while…' }
			});

			const region = screen.getByTestId('save-announcement');
			expect(region).toHaveTextContent('');

			await vi.advanceTimersByTimeAsync(STALL_AFTER_MS / 2);
			expect(region).toHaveTextContent('');

			await vi.advanceTimersByTimeAsync(STALL_AFTER_MS);
			expect(region).toHaveTextContent(strings.editor.announceStillSaving);

			const mutations: MutationRecord[] = [];
			const observer = new MutationObserver((records) => mutations.push(...records));
			observer.observe(region, { childList: true, characterData: true, subtree: true });

			// The save is still unsettled and nothing else changed: the still-unsettled state
			// must not be re-announced on every further tick.
			await vi.advanceTimersByTimeAsync(STALL_AFTER_MS);
			observer.disconnect();
			expect(mutations).toHaveLength(0);
			expect(region).toHaveTextContent(strings.editor.announceStillSaving);
		});

		it('does not throw when the component unmounts while a save is still stalling', async () => {
			vi.spyOn(db.entries, 'put').mockReturnValueOnce(new Promise(() => {}) as never);

			const { unmount } = mount(EntryEditor, { props: { entry: null, journalId: JOURNAL } });

			await fireEvent.input(screen.getByTestId('entry-body'), {
				target: { value: 'Typing, then leaving…' }
			});

			expect(() => unmount()).not.toThrow();

			// The stall timer's `$effect` cleanup should have cleared the pending setTimeout on
			// unmount; running well past the threshold must not throw or touch a torn-down component.
			// (If it throws, this `await` propagates that and fails the test.)
			await vi.advanceTimersByTimeAsync(STALL_AFTER_MS * 2);
		});
	});
});
