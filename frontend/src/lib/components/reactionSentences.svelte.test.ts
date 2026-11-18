import { render as mount, screen, waitFor } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import ReactionSentences from './ReactionSentences.svelte';
import HomePage from '../../routes/(journaler)/home/+page.svelte';
import EntryPage from '../../routes/(journaler)/entries/[id]/+page.svelte';
import { HOME_LIMIT } from '#lib/reactions/sentences.ts';
import { strings } from '#lib/strings.ts';
import { db, type MirrorReaction } from '#lib/sync/db.ts';
import { engine } from '#lib/sync/engine.ts';
import { putReaction } from '#lib/sync/mirror.ts';
import { listAllReactions, listEntryReactions } from '#lib/sync/reactions.ts';
import { rememberAuth } from '#lib/sync/session.ts';
import { makeEntry, makeJournal, makeReaction } from '#lib/sync/test-helpers.ts';

/**
 * Component tests for reaction sentence rendering. Three surfaces:
 * 1. The entry-page display (per-entry reaction sentences)
 * 2. The home-page display (recent entries with reactions)
 * 3. The entry route itself, for the trash-gate boundary check
 */

vi.mock('$app/paths', () => import('#lib/testing/appPaths.ts').then((m) => m.appPaths()));
vi.mock('$app/navigation', () => ({ goto: vi.fn() }));
vi.mock('$app/state', () => ({
	page: { params: { id: 'entry-1' }, url: new URL('http://localhost/entries/entry-1') }
}));
vi.mock('#lib/sync/engine.ts', () => ({
	engine: { syncNow: vi.fn(() => Promise.resolve()), subscribe: vi.fn(() => () => {}) }
}));
vi.mock('#lib/sync/api.ts', () => ({ syncPull: vi.fn(), syncPush: vi.fn() }));
vi.mock('#lib/api/auth.ts', () => ({
	fetchMe: vi.fn(() => Promise.reject(new Error('offline')))
}));
vi.mock('#lib/api/journals.ts', () => ({
	listJournals: vi.fn(() => Promise.reject(new Error('offline')))
}));
// Real by default (the pattern already used in `viewer/askPage/`): most tests run the
// genuine mirror reads, and only the out-of-order tests below reach for `mockImplementationOnce`
// to hold one specific call back so a stale response resolves after a fresher one.
vi.mock('#lib/sync/reactions.ts', async (importOriginal) => {
	const actual = await importOriginal<typeof import('#lib/sync/reactions.ts')>();
	return {
		...actual,
		listEntryReactions: vi.fn(actual.listEntryReactions),
		listAllReactions: vi.fn(actual.listAllReactions)
	};
});

describe('the entry-page reaction sentences', () => {
	beforeEach(async () => {
		vi.clearAllMocks();
		vi.mocked(engine.subscribe).mockReturnValue(() => {});
		await db.reactions.clear();
		await db.entries.clear();
		await db.journals.clear();
		await db.meta.clear();
		localStorage.clear();
	});

	it('component renders nothing when empty', async () => {
		mount(ReactionSentences, { props: { entryId: 'entry-1' } });

		expect(screen.queryByTestId('entry-reactions')).toBeNull();
	});

	it('component renders one line per person', async () => {
		const row1 = {
			...makeReaction({
				id: 'r1',
				entry_id: 'entry-1',
				person_id: 'person-1',
				person_display_name: 'Jill',
				emoji: '❤️',
				label: 'a heart'
			}),
			is_deleted: 0
		};
		const row2 = {
			...makeReaction({
				id: 'r2',
				entry_id: 'entry-1',
				person_id: 'person-2',
				person_display_name: 'Jack',
				emoji: '🫂',
				label: 'a hug'
			}),
			is_deleted: 0
		};
		await putReaction(db, row1);
		await putReaction(db, row2);

		mount(ReactionSentences, { props: { entryId: 'entry-1' } });

		const sentences = await screen.findAllByTestId('reaction-sentence');
		expect(sentences).toHaveLength(2);
	});

	it('component never renders a bare emoji', async () => {
		const row = {
			...makeReaction({
				entry_id: 'entry-1',
				person_display_name: 'Jill',
				emoji: '🚲',
				label: 'a bicycle'
			}),
			is_deleted: 0
		};
		await putReaction(db, row);

		mount(ReactionSentences, { props: { entryId: 'entry-1' } });

		const sentence = await screen.findByTestId('reaction-sentence');
		const text = sentence.textContent ?? '';
		expect(text).toContain('a bicycle');
		expect(text.length).toBeGreaterThan(1);
	});

	it('component refreshes on a sync tick', async () => {
		mount(ReactionSentences, { props: { entryId: 'entry-1' } });
		expect(screen.queryByTestId('entry-reactions')).toBeNull();

		// Seed a reaction after mount
		const row = {
			...makeReaction({
				entry_id: 'entry-1',
				person_display_name: 'Jill',
				emoji: '❤️',
				label: 'a heart'
			}),
			is_deleted: 0
		};
		await putReaction(db, row);

		// Capture and invoke the subscribe listener
		const listener = vi.mocked(engine.subscribe).mock.calls.at(-1)?.[0];
		expect(listener).toBeTypeOf('function');
		listener?.('idle');

		// The sentence should now appear without a remount
		await waitFor(() => {
			expect(screen.getByTestId('entry-reactions')).toBeInTheDocument();
		});
		expect(await screen.findByTestId('reaction-sentence')).toBeInTheDocument();
	});

	it('component excludes tombstoned rows', async () => {
		const row1 = {
			...makeReaction({
				id: 'r1',
				entry_id: 'entry-1',
				person_display_name: 'Jill',
				emoji: '❤️',
				label: 'a heart'
			}),
			is_deleted: 0
		};
		const row2 = {
			...makeReaction({
				id: 'r2',
				entry_id: 'entry-1',
				person_display_name: 'Jack',
				emoji: '🫂',
				label: 'a hug'
			}),
			is_deleted: 1
		};
		await putReaction(db, row1);
		await putReaction(db, row2);

		mount(ReactionSentences, { props: { entryId: 'entry-1' } });

		const sentences = await screen.findAllByTestId('reaction-sentence');
		expect(sentences).toHaveLength(1);
		expect(sentences[0].textContent).toContain('Jill');
	});

	// Handoff risk area #1: confirms `refreshToken` actually protects this component, unlike
	// `ReactionBar.svelte`'s sibling guard (see `reactionBar.svelte.test.ts`'s
	// "an out-of-order refresh does not clobber..."), which was CONFIRMED broken because its
	// `refresh()` assigns `mine = await myEmoji(...)` with no token check at all. This
	// component's `refresh()` does check `if (token === refreshToken) rows = found;` before
	// applying a result — this test proves that check actually closes the gap rather than just
	// existing in the source.
	it('an out-of-order initial load does not clobber a newer, correct mirror read with a stale one', async () => {
		const realListEntryReactions = (
			await vi.importActual<typeof import('#lib/sync/reactions.ts')>('#lib/sync/reactions.ts')
		).listEntryReactions;
		let releaseFirstCall = (): void => {};
		vi.mocked(listEntryReactions).mockImplementationOnce(async (...args) => {
			// Read now, before the reaction exists, so the captured result is `[]` — then hold it
			// back so it resolves after the later, correct `engine.subscribe` refresh below.
			const staleResult = await realListEntryReactions(...args);
			await new Promise<void>((resolve) => {
				releaseFirstCall = resolve;
			});
			return staleResult;
		});

		mount(ReactionSentences, { props: { entryId: 'entry-1' } });
		await waitFor(() => expect(vi.mocked(listEntryReactions)).toHaveBeenCalledTimes(1), {
			interval: 1
		});
		// Invoking an async mock returns its promise synchronously, before the internal `await`s
		// settle, so this is safe to grab right away.
		const firstCallSettled = vi.mocked(listEntryReactions).mock.results[0]?.value as Promise<
			MirrorReaction[]
		>;

		// The reaction now exists. The subscribe-triggered refresh is not intercepted, so it
		// reads and resolves immediately with the correct, current state.
		const row = {
			...makeReaction({
				entry_id: 'entry-1',
				person_display_name: 'Jill',
				emoji: '❤️',
				label: 'a heart'
			}),
			is_deleted: 0
		};
		await putReaction(db, row);
		const listener = vi.mocked(engine.subscribe).mock.calls.at(-1)?.[0];
		await listener?.('idle');
		await waitFor(() => expect(screen.getByTestId('reaction-sentence')).toBeInTheDocument());

		// Now let the stale, slower initial-load response land. Wait for its own promise to
		// settle, then flush a macrotask so Svelte's effect scheduler has had a turn to apply
		// the resulting `rows = []` assignment, if the guard failed to stop it — a bare
		// `waitFor` right after release would false-pass here (see
		// qa-boundary-tester-delay-injection-vitest-race memory).
		releaseFirstCall();
		await firstCallSettled;
		await new Promise((resolve) => setTimeout(resolve, 0));

		expect(screen.getByTestId('reaction-sentence')).toBeInTheDocument();
	});

	it('the component renders the viewer heading when given one', async () => {
		const row = {
			...makeReaction({
				entry_id: 'entry-1',
				person_display_name: 'Jill',
				emoji: '❤️',
				label: 'a heart'
			}),
			is_deleted: 0
		};
		await putReaction(db, row);

		mount(ReactionSentences, {
			props: { entryId: 'entry-1', heading: strings.reactions.readHeading }
		});

		expect(await screen.findByText(strings.reactions.readHeading)).toBeInTheDocument();
		expect(screen.queryByText(strings.reactions.entryHeading)).toBeNull();
	});

	it("the component marks the reader's own line", async () => {
		const mine = {
			...makeReaction({
				id: 'r1',
				entry_id: 'entry-1',
				person_id: 'reader-1',
				person_display_name: 'Reader',
				emoji: '❤️',
				label: 'a heart'
			}),
			is_deleted: 0
		};
		const theirs = {
			...makeReaction({
				id: 'r2',
				entry_id: 'entry-1',
				person_id: 'person-2',
				person_display_name: 'Jack',
				emoji: '🫂',
				label: 'a hug'
			}),
			is_deleted: 0
		};
		await putReaction(db, mine);
		await putReaction(db, theirs);

		mount(ReactionSentences, { props: { entryId: 'entry-1', youPersonId: 'reader-1' } });

		const sentences = await screen.findAllByTestId('reaction-sentence');
		expect(sentences).toHaveLength(2);
		const mineNodes = sentences.filter((node) => node.getAttribute('data-mine') === 'true');
		expect(mineNodes).toHaveLength(1);
		expect(mineNodes[0].textContent).toContain(strings.reactions.you);
	});

	it("the journaler's two mounts are unchanged", async () => {
		const row = {
			...makeReaction({
				entry_id: 'entry-1',
				person_display_name: 'Jill',
				emoji: '❤️',
				label: 'a heart'
			}),
			is_deleted: 0
		};
		await putReaction(db, row);

		mount(ReactionSentences, { props: { entryId: 'entry-1' } });

		expect(await screen.findByText(strings.reactions.entryHeading)).toBeInTheDocument();
		const sentence = await screen.findByTestId('reaction-sentence');
		expect(sentence).not.toHaveAttribute('data-mine');
	});
});

describe("home's recent reactions", () => {
	beforeEach(async () => {
		vi.clearAllMocks();
		vi.mocked(engine.subscribe).mockReturnValue(() => {});
		await db.reactions.clear();
		await db.entries.clear();
		await db.journals.clear();
		await db.meta.clear();
		localStorage.clear();
	});

	it('home shows the most recent entries only', async () => {
		// Create a journal and seed auth so ownJournalId resolves
		const journal = makeJournal({ id: 'j1' });
		await db.journals.put(journal);
		await rememberAuth(db, {
			status: { setup_complete: true, signed_in: true },
			person_id: 'journaler-1',
			journal_id: 'j1',
			is_steward: false,
			display_name: 'Mary',
			has_grants: false,
			default_surface: null
		});

		// Create 5 entries with reactions, each with different timestamps
		for (let i = 0; i < 5; i++) {
			const entry = makeEntry({
				id: `entry-${i}`,
				journal_id: 'j1',
				title: `Entry ${i}`,
				created_at: `2026-01-0${i + 1}T00:00:00Z`
			});
			await db.entries.put({ ...entry, is_deleted: 0, is_conflict: 0 });

			// Add a reaction to each with incrementing timestamps
			const reaction = {
				...makeReaction({
					id: `reaction-${i}`,
					entry_id: `entry-${i}`,
					person_display_name: `Person${i}`,
					emoji: '❤️',
					label: 'a heart',
					created_at: `2026-01-0${i + 1}T00:00:00Z`
				}),
				is_deleted: 0
			};
			await putReaction(db, reaction);
		}

		mount(HomePage);

		await waitFor(async () => {
			const links = await screen.findAllByTestId('home-reactions-open');
			expect(links).toHaveLength(HOME_LIMIT);
		});
	});

	it('home renders nothing with no reactions', async () => {
		const journal = makeJournal({ id: 'j1' });
		await db.journals.put(journal);
		await rememberAuth(db, {
			status: { setup_complete: true, signed_in: true },
			person_id: 'journaler-1',
			journal_id: 'j1',
			is_steward: false,
			display_name: 'Mary',
			has_grants: false,
			default_surface: null
		});

		mount(HomePage);

		await waitFor(() => {
			expect(screen.queryByTestId('home-reactions')).toBeNull();
		});
	});

	it('home links to the memory', async () => {
		const journal = makeJournal({ id: 'j1' });
		await db.journals.put(journal);
		await rememberAuth(db, {
			status: { setup_complete: true, signed_in: true },
			person_id: 'journaler-1',
			journal_id: 'j1',
			is_steward: false,
			display_name: 'Mary',
			has_grants: false,
			default_surface: null
		});

		const entry = makeEntry({
			id: 'entry-xyz',
			journal_id: 'j1',
			title: 'A memory'
		});
		await db.entries.put({ ...entry, is_deleted: 0, is_conflict: 0 });

		const reaction = {
			...makeReaction({
				entry_id: 'entry-xyz',
				person_display_name: 'Ruth',
				emoji: '❤️',
				label: 'a heart'
			}),
			is_deleted: 0
		};
		await putReaction(db, reaction);

		mount(HomePage);

		const link = await screen.findByTestId('home-reactions-open');
		expect(link).toHaveAttribute('href', '/entries/entry-xyz');
	});

	it('home shows all of them at exactly HOME_LIMIT, not just above it', async () => {
		// The existing "most recent entries only" test only exercises the above-max side
		// (5 entries, HOME_LIMIT=3). This pins the at-max boundary: exactly HOME_LIMIT entries
		// must all still show, none truncated.
		const journal = makeJournal({ id: 'j1' });
		await db.journals.put(journal);
		await rememberAuth(db, {
			status: { setup_complete: true, signed_in: true },
			person_id: 'journaler-1',
			journal_id: 'j1',
			is_steward: false,
			display_name: 'Mary',
			has_grants: false,
			default_surface: null
		});

		for (let i = 0; i < HOME_LIMIT; i++) {
			const entry = makeEntry({
				id: `entry-${i}`,
				journal_id: 'j1',
				title: `Entry ${i}`,
				created_at: `2026-01-0${i + 1}T00:00:00Z`
			});
			await db.entries.put({ ...entry, is_deleted: 0, is_conflict: 0 });

			const reaction = {
				...makeReaction({
					id: `reaction-${i}`,
					entry_id: `entry-${i}`,
					person_display_name: `Person${i}`,
					emoji: '❤️',
					label: 'a heart',
					created_at: `2026-01-0${i + 1}T00:00:00Z`
				}),
				is_deleted: 0
			};
			await putReaction(db, reaction);
		}

		mount(HomePage);

		const links = await waitFor(async () => {
			const found = await screen.findAllByTestId('home-reactions-open');
			expect(found).toHaveLength(HOME_LIMIT);
			return found;
		});
		expect(links).toHaveLength(HOME_LIMIT);
	});

	// Handoff risk area #2: neither `reactionSentences()`'s per-person sort nor this sort
	// (`groups.sort((a, b) => b.at.localeCompare(a.at))`) breaks a tie with a secondary key, so
	// two entries whose newest reaction shares an exact timestamp resolve by whatever order
	// `listAllMirrorReactions()` happened to hand them — which itself tie-breaks on `id`
	// descending. This pins that chain end to end rather than asserting it's the "right" order:
	// there isn't a defined one, only a deterministic one.
	it('two entries tied on their newest reaction timestamp resolve by the mirror read order, not entry recency', async () => {
		const journal = makeJournal({ id: 'j1' });
		await db.journals.put(journal);
		await rememberAuth(db, {
			status: { setup_complete: true, signed_in: true },
			person_id: 'journaler-1',
			journal_id: 'j1',
			is_steward: false,
			display_name: 'Mary',
			has_grants: false,
			default_surface: null
		});

		const tie = '2026-01-01T00:00:00Z';
		for (const suffix of ['a', 'b']) {
			const entry = makeEntry({
				id: `entry-${suffix}`,
				journal_id: 'j1',
				title: `Entry ${suffix}`,
				created_at: tie
			});
			await db.entries.put({ ...entry, is_deleted: 0, is_conflict: 0 });

			const reaction = {
				...makeReaction({
					id: `reaction-${suffix}`,
					entry_id: `entry-${suffix}`,
					person_display_name: `Person ${suffix}`,
					emoji: '❤️',
					label: 'a heart',
					created_at: tie
				}),
				is_deleted: 0
			};
			await putReaction(db, reaction);
		}

		mount(HomePage);

		const links = await waitFor(async () => {
			const found = await screen.findAllByTestId('home-reactions-open');
			expect(found).toHaveLength(2);
			return found;
		});
		// `listAllMirrorReactions()`'s tie-break (`b.id.localeCompare(a.id)`) puts the
		// lexicographically larger reaction id first on an exact-timestamp tie — 'reaction-b'
		// before 'reaction-a' — which this whole chain preserves through to render order.
		expect(links[0]).toHaveAttribute('href', '/entries/entry-b');
		expect(links[1]).toHaveAttribute('href', '/entries/entry-a');
	});

	// Handoff risk area #1: same confirmation as the entry-page's out-of-order test above, for
	// `refreshRecentReactions()`'s own `recentRefreshToken` guard.
	it('an out-of-order initial load does not clobber a newer, correct recent-reactions read with a stale one', async () => {
		const journal = makeJournal({ id: 'j1' });
		await db.journals.put(journal);
		await rememberAuth(db, {
			status: { setup_complete: true, signed_in: true },
			person_id: 'journaler-1',
			journal_id: 'j1',
			is_steward: false,
			display_name: 'Mary',
			has_grants: false,
			default_surface: null
		});

		const realListAllReactions = (
			await vi.importActual<typeof import('#lib/sync/reactions.ts')>('#lib/sync/reactions.ts')
		).listAllReactions;
		let releaseFirstCall = (): void => {};
		vi.mocked(listAllReactions).mockImplementationOnce(async () => {
			// Read now, before the entry/reaction exist, so the captured result is `[]` — then
			// hold it back so it resolves after the later, correct `engine.subscribe` refresh.
			const staleResult = await realListAllReactions();
			await new Promise<void>((resolve) => {
				releaseFirstCall = resolve;
			});
			return staleResult;
		});

		mount(HomePage);
		await waitFor(() => expect(vi.mocked(listAllReactions)).toHaveBeenCalledTimes(1), {
			interval: 1
		});
		const firstCallSettled = vi.mocked(listAllReactions).mock.results[0]?.value as Promise<
			MirrorReaction[]
		>;

		const entry = makeEntry({ id: 'entry-late', journal_id: 'j1', title: 'A late memory' });
		await db.entries.put({ ...entry, is_deleted: 0, is_conflict: 0 });
		const reaction = {
			...makeReaction({
				entry_id: 'entry-late',
				person_display_name: 'Ruth',
				emoji: '❤️',
				label: 'a heart'
			}),
			is_deleted: 0
		};
		await putReaction(db, reaction);

		// `TodaysQuestion` also calls `engine.subscribe`, so `.at(-1)` is not reliably Home's own
		// listener — invoke every captured subscriber; the others are harmless no-ops here.
		for (const [subscriber] of vi.mocked(engine.subscribe).mock.calls) {
			await subscriber('idle');
		}
		await waitFor(() => expect(screen.getByTestId('home-reactions-open')).toBeInTheDocument());

		// Now let the stale, slower initial-load response land — it must not clobber the section
		// back to empty. Flush a macrotask after it settles, same reasoning as the entry-page
		// test above.
		releaseFirstCall();
		await firstCallSettled;
		await new Promise((resolve) => setTimeout(resolve, 0));

		expect(screen.getByTestId('home-reactions-open')).toBeInTheDocument();
	});
});

describe("the entry route's trash gate", () => {
	beforeEach(async () => {
		vi.clearAllMocks();
		vi.mocked(engine.subscribe).mockReturnValue(() => {});
		await db.reactions.clear();
		await db.entries.clear();
		await db.journals.clear();
		await db.meta.clear();
		localStorage.clear();
	});

	async function setRouteId(id: string): Promise<void> {
		// Same technique as `viewer/askPage/helpers.ts`'s `setUrl`: `$app/state` is mocked to a
		// plain mutable stub above, so this reaches past the ambient SvelteKit type to mutate it.
		const mod = (await import('$app/state')) as unknown as { page: { params: { id: string } } };
		mod.page.params = { id };
	}

	// Handoff risk area #3: the handoff assumed the entry page's existing `getEntry(id)` call is
	// already a trash gate. It is not — `getEntry` -> `getMirrorEntry` is a bare `db.entries.get`
	// with no `is_deleted` filter (unlike Home's loader, which explicitly filters). The in-app
	// UI never links here for a trashed entry (the trash view's own list renders a Restore
	// button instead of an "open" link — see `journal/+page.svelte`), but nothing stops a stale
	// bookmark, a browser back-button, or an old push-notification link from reaching this route
	// for an entry that has since been trashed. This is pre-existing behavior, not a phase-6
	// regression (`ReactionSentences.svelte` itself has no liveness check of its own, by design,
	// trusting the route) — pinned here as a documented gap, not fixed, since closing it is a
	// route-level decision outside this phase's scope.
	it('renders a trashed entry (and its reaction sentences) when navigated to directly', async () => {
		const entry = makeEntry({ id: 'entry-trashed', journal_id: 'j1', body: 'A trashed memory.' });
		await db.entries.put({ ...entry, is_deleted: 1, is_conflict: 0 });
		const reaction = {
			...makeReaction({
				entry_id: 'entry-trashed',
				person_display_name: 'Jill',
				emoji: '❤️',
				label: 'a heart'
			}),
			is_deleted: 0
		};
		await putReaction(db, reaction);
		await setRouteId('entry-trashed');

		mount(EntryPage);

		expect(await screen.findByTestId('entry-read')).toBeInTheDocument();
		expect(await screen.findByTestId('reaction-sentence')).toBeInTheDocument();
	});

	it('renders nothing for an id absent from the mirror entirely', async () => {
		await setRouteId('entry-never-existed');

		mount(EntryPage);

		expect(await screen.findByTestId('entry-read-error')).toBeInTheDocument();
		expect(screen.queryByTestId('entry-reactions')).toBeNull();
	});
});
