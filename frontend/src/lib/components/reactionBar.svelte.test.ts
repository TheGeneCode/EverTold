import { fireEvent, render as mount, screen, waitFor } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import ReactionBar from '#lib/components/ReactionBar.svelte';
import { strings } from '#lib/strings.ts';
import { db } from '#lib/sync/db.ts';
import { engine } from '#lib/sync/engine.ts';
import { putReaction } from '#lib/sync/mirror.ts';
import { myEmoji, toggleReaction } from '#lib/sync/reactions.ts';
import { makeReaction } from '#lib/sync/test-helpers.ts';

/**
 * The reaction bar's own contract, isolated from the page it mounts on: the accessibility
 * pairing of `aria-pressed`/`aria-label`, the optimistic write, the "More…" disclosure, and the
 * free-entry gate. `viewer/askPage/` is the model for mounting over a real mirror.
 */

vi.mock('#lib/sync/engine.ts', () => ({
	engine: { syncNow: vi.fn(() => Promise.resolve()), subscribe: vi.fn(() => () => {}) }
}));
vi.mock('#lib/sync/api.ts', () => ({ syncPull: vi.fn(), syncPush: vi.fn() }));
vi.mock('#lib/sync/reactions.ts', async (importOriginal) => {
	const actual = await importOriginal<typeof import('#lib/sync/reactions.ts')>();
	return {
		...actual,
		toggleReaction: vi.fn(actual.toggleReaction),
		myEmoji: vi.fn(actual.myEmoji)
	};
});

const PROPS = { entryId: 'entry-1', personId: 'person-1', writerName: 'Mary' };

async function seedMine(overrides: Parameters<typeof makeReaction>[0] = {}): Promise<void> {
	await putReaction(
		db,
		makeReaction({
			id: 'mine',
			entry_id: 'entry-1',
			person_id: 'person-1',
			emoji: '❤️',
			...overrides
		})
	);
}

describe('the reaction bar', () => {
	beforeEach(async () => {
		vi.clearAllMocks();
		vi.mocked(engine.subscribe).mockReturnValue(() => {});
		const realReactions =
			await vi.importActual<typeof import('#lib/sync/reactions.ts')>('#lib/sync/reactions.ts');
		vi.mocked(toggleReaction).mockImplementation(realReactions.toggleReaction);
		vi.mocked(myEmoji).mockImplementation(realReactions.myEmoji);
		await db.reactions.clear();
		await db.outbox.clear();
		await db.meta.clear();
	});

	it('renders five default buttons, none pressed, over an empty mirror', async () => {
		mount(ReactionBar, { props: PROPS });

		const buttons = screen.getAllByTestId(/^reaction-\d$/);
		expect(buttons).toHaveLength(5);
		for (const button of buttons) {
			expect(button).toHaveAttribute('aria-pressed', 'false');
		}
	});

	it('labels a button by its English name', async () => {
		mount(ReactionBar, { props: PROPS });

		expect(screen.getByTestId('reaction-0')).toHaveAccessibleName(
			strings.reactions.send('a heart')
		);
	});

	it('tapping a default sends it', async () => {
		mount(ReactionBar, { props: PROPS });

		await fireEvent.click(screen.getByTestId('reaction-0'));

		await waitFor(async () => expect(await db.reactions.count()).toBe(1));
		const [row] = await db.reactions.toArray();
		expect(row).toMatchObject({ emoji: '❤️', person_id: 'person-1', is_deleted: 0 });
		const ops = await db.outbox.toArray();
		expect(ops).toHaveLength(1);
		expect(ops[0].payload).toMatchObject({ emoji: '❤️', on: true });
	});

	it('a sent reaction reads as pressed', async () => {
		await seedMine();

		mount(ReactionBar, { props: PROPS });

		const button = await screen.findByTestId('reaction-0');
		await waitFor(() => expect(button).toHaveAttribute('aria-pressed', 'true'));
		expect(button).toHaveAccessibleName(strings.reactions.sent('a heart'));
	});

	it('the bar marks a sent default as pressed', async () => {
		await seedMine();

		mount(ReactionBar, { props: PROPS });

		const pressed = await screen.findByTestId('reaction-0');
		await waitFor(() => expect(pressed).toHaveAttribute('aria-pressed', 'true'));
		const unpressed = screen.getByTestId('reaction-1');
		expect(unpressed).toHaveAttribute('aria-pressed', 'false');
		expect(pressed.className).not.toBe(unpressed.className);
	});

	it('the bar marks a sent palette emoji as pressed', async () => {
		await seedMine({ id: 'mine-bike', emoji: '🚲' });

		mount(ReactionBar, { props: PROPS });
		await fireEvent.click(screen.getByTestId('reaction-more'));

		const button = await screen.findByTestId('reaction-palette-🚲');
		await waitFor(() => expect(button).toHaveAttribute('aria-pressed', 'true'));
	});

	it('tapping a default flips its pressed styling without a sync round trip', async () => {
		mount(ReactionBar, { props: PROPS });
		const button = screen.getByTestId('reaction-0');
		const restClassName = button.className;

		// The `send()` optimistic update, not `engine.subscribe`'s refresh — the mocked
		// `subscribe` listener is never invoked in this test, so a pressed class appearing here
		// can only have come from `send()`'s own `mine` update on the resolved write.
		await fireEvent.click(button);

		await waitFor(() => expect(button).toHaveAttribute('aria-pressed', 'true'));
		expect(button.className).not.toBe(restClassName);
	});

	it('tapping a sent reaction takes it back', async () => {
		await seedMine();

		mount(ReactionBar, { props: PROPS });

		const button = await screen.findByTestId('reaction-0');
		await waitFor(() => expect(button).toHaveAttribute('aria-pressed', 'true'));
		await fireEvent.click(button);

		await waitFor(async () => {
			const [row] = await db.reactions.toArray();
			expect(row.is_deleted).toBe(1);
		});
		const ops = await db.outbox.toArray();
		expect(ops).toHaveLength(1);
		expect(ops[0].payload).toMatchObject({ on: false });
	});

	it("another person's reaction does not read as mine", async () => {
		await seedMine({ id: 'theirs', person_id: 'person-2' });

		mount(ReactionBar, { props: PROPS });

		await waitFor(async () => expect(await db.reactions.count()).toBe(1));
		expect(screen.getByTestId('reaction-0')).toHaveAttribute('aria-pressed', 'false');
	});

	it('More opens the palette', async () => {
		mount(ReactionBar, { props: PROPS });

		expect(screen.queryByTestId('reaction-palette')).toBeNull();
		await fireEvent.click(screen.getByTestId('reaction-more'));

		expect(screen.getByTestId('reaction-palette')).toBeInTheDocument();
	});

	it('a palette emoji sends', async () => {
		mount(ReactionBar, { props: PROPS });
		await fireEvent.click(screen.getByTestId('reaction-more'));

		await fireEvent.click(screen.getByLabelText(strings.reactions.send('🚲')));

		await waitFor(async () => expect(await db.reactions.count()).toBe(1));
		const [row] = await db.reactions.toArray();
		expect(row.emoji).toBe('🚲');
	});

	it('free entry rejects a message', async () => {
		mount(ReactionBar, { props: PROPS });
		await fireEvent.click(screen.getByTestId('reaction-more'));

		await fireEvent.input(screen.getByTestId('reaction-other-input'), {
			target: { value: 'lovely story' }
		});
		await fireEvent.click(screen.getByTestId('reaction-other-submit'));

		expect(await screen.findByTestId('reaction-error')).toHaveTextContent(
			strings.reactions.otherInvalid
		);
		expect(await db.reactions.count()).toBe(0);
		expect(await db.outbox.count()).toBe(0);
		expect(vi.mocked(toggleReaction)).not.toHaveBeenCalled();
	});

	it('free entry accepts an emoji', async () => {
		mount(ReactionBar, { props: PROPS });
		await fireEvent.click(screen.getByTestId('reaction-more'));

		await fireEvent.input(screen.getByTestId('reaction-other-input'), { target: { value: '🌻' } });
		await fireEvent.click(screen.getByTestId('reaction-other-submit'));

		await waitFor(async () => expect(await db.reactions.count()).toBe(1));
		const [row] = await db.reactions.toArray();
		expect(row.emoji).toBe('🌻');
		// The disclosure closes on a successful send; reopening proves the field itself was
		// cleared rather than just hidden.
		expect(screen.queryByTestId('reaction-palette')).toBeNull();
		await fireEvent.click(screen.getByTestId('reaction-more'));
		expect((screen.getByTestId('reaction-other-input') as HTMLInputElement).value).toBe('');
	});

	it('a failed send shows a status, not a dialog', async () => {
		vi.mocked(toggleReaction).mockRejectedValueOnce(new Error('offline'));
		mount(ReactionBar, { props: PROPS });

		await fireEvent.click(screen.getByTestId('reaction-0'));

		const error = await screen.findByTestId('reaction-error');
		expect(error).toHaveAttribute('role', 'status');
		expect(error).toHaveTextContent(strings.reactions.failed);
		expect(screen.queryByRole('dialog')).toBeNull();
	});

	it('bar refreshes on a sync tick', async () => {
		mount(ReactionBar, { props: PROPS });
		expect(screen.getByTestId('reaction-0')).toHaveAttribute('aria-pressed', 'false');

		await seedMine();
		const listener = vi.mocked(engine.subscribe).mock.calls.at(-1)?.[0];
		expect(listener).toBeTypeOf('function');
		listener?.('idle');

		await waitFor(() =>
			expect(screen.getByTestId('reaction-0')).toHaveAttribute('aria-pressed', 'true')
		);
	});

	// Handoff risk area #3: `mine` is loaded by two separate `$effect`s (the initial load, and
	// the `engine.subscribe` refresh) that both call `refresh()`, and `refresh()` does
	// `mine = await myEmoji(...)` with no sequencing guard. Make the *initial* load's `myEmoji`
	// read happen (and capture an empty result, since nothing is seeded yet) but not *resolve*
	// until after a later, faster `engine.subscribe` refresh has already landed the correct
	// state — i.e. force the two responses to arrive out of order. A correct implementation
	// would still show the reaction as pressed once both promises have settled; this pins the
	// actual result, which is the older, stale response winning last-write-wins and clobbering
	// the newer, correct one back to unpressed.
	it('an out-of-order refresh does not clobber a newer, correct mirror read with a stale one', async () => {
		const realMyEmoji = (
			await vi.importActual<typeof import('#lib/sync/reactions.ts')>('#lib/sync/reactions.ts')
		).myEmoji;
		let releaseFirstCall = (): void => {};
		vi.mocked(myEmoji).mockImplementationOnce(async (...args) => {
			// Read now — before the row exists — so the captured result is `[]`, then hold it
			// back so it resolves after the later, correct refresh below.
			const staleResult = await realMyEmoji(...args);
			await new Promise<void>((resolve) => {
				releaseFirstCall = resolve;
			});
			return staleResult;
		});

		mount(ReactionBar, { props: PROPS });
		await waitFor(() => expect(vi.mocked(myEmoji)).toHaveBeenCalledTimes(1));
		// The mock's own promise for that first call — invoking an async mock returns a promise
		// synchronously, before its internal `await`s settle, so this is safe to grab now.
		const firstCallSettled = vi.mocked(myEmoji).mock.results[0]?.value as Promise<string[]>;

		// The row now exists. The subscribe-triggered refresh is not intercepted, so it reads
		// and resolves immediately with the correct, current state.
		await seedMine();
		const listener = vi.mocked(engine.subscribe).mock.calls.at(-1)?.[0];
		await listener?.('idle');
		await waitFor(() =>
			expect(screen.getByTestId('reaction-0')).toHaveAttribute('aria-pressed', 'true')
		);

		// Now let the stale, slower initial-load response land. Wait for its own promise to
		// settle, then flush a macrotask so Svelte's effect scheduler has had a turn to apply the
		// resulting `mine = []` assignment to the DOM — `waitFor` alone is not enough here: it
		// resolves the instant its callback first passes, and at that instant the DOM is *still*
		// showing the pre-clobber "true" from the earlier, correct refresh, so a bare `waitFor`
		// would report a false pass without ever observing the regression that follows a tick
		// later. Only after this explicit flush does the assertion see the real, settled state.
		releaseFirstCall();
		await firstCallSettled;
		await new Promise((resolve) => setTimeout(resolve, 0));

		expect(screen.getByTestId('reaction-0')).toHaveAttribute('aria-pressed', 'true');
	});

	// Handoff risk area #2 (the known, deliberately-deferred TOCTOU in `toggleReaction`, now
	// reachable from a real tap target): nothing debounces a button while its own `send()` is in
	// flight, so two overlapping taps on the same default can both read `existing === undefined`
	// and each mint a fresh row. This does not assert a single winner (the race is real, not
	// always won — same caveat as `reactions.test.ts`'s own concurrent-toggle regression test) —
	// it asserts the bar never throws/shows a dialog under the race, and documents which outcome
	// happened via the live-row count.
	it('a fast double-tap on the same default does not crash the bar (may double-write, per the known TOCTOU)', async () => {
		mount(ReactionBar, { props: PROPS });
		const button = screen.getByTestId('reaction-0');

		await Promise.all([fireEvent.click(button), fireEvent.click(button)]);

		await waitFor(async () => expect(await db.outbox.count()).toBeGreaterThanOrEqual(1));
		expect(screen.queryByTestId('reaction-error')).toBeNull();
		const liveRows = (await db.reactions.toArray()).filter(
			(row) => row.emoji === '❤️' && row.is_deleted === 0
		);
		// Either the race was avoided (one live row) or it was hit (two live rows for the same
		// triple, per phase-4's already-documented "compound index is not unique client-side"
		// gap) — both are acceptable outcomes for this assertion; a *third* row, or a thrown
		// error, would not be.
		expect(liveRows.length).toBeGreaterThanOrEqual(1);
		expect(liveRows.length).toBeLessThanOrEqual(2);
	});

	// Handoff risk area #4: the error paragraph (`{#if error}`) is a sibling of the `{#if open}`
	// palette block, not nested inside it — so closing "More" after a rejected free-entry attempt
	// does not clear `error`. Only the *next* `send()` call resets it. Pinning this as documented
	// current behavior: it is a stuck status line, not data loss, but worth a deliberate call on
	// whether the disclosure should clear it on close.
	it('a stale free-entry error survives closing the disclosure (not cleared until the next send)', async () => {
		mount(ReactionBar, { props: PROPS });
		await fireEvent.click(screen.getByTestId('reaction-more'));
		await fireEvent.input(screen.getByTestId('reaction-other-input'), {
			target: { value: 'lovely story' }
		});
		await fireEvent.click(screen.getByTestId('reaction-other-submit'));
		expect(await screen.findByTestId('reaction-error')).toHaveTextContent(
			strings.reactions.otherInvalid
		);

		await fireEvent.click(screen.getByTestId('reaction-more'));
		expect(screen.queryByTestId('reaction-palette')).toBeNull();

		expect(screen.getByTestId('reaction-error')).toHaveTextContent(strings.reactions.otherInvalid);
	});
});
