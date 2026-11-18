import { render as mount, screen, waitFor } from '@testing-library/svelte';
import { createRawSnippet } from 'svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import JournalerLayout from '../../routes/(journaler)/+layout.svelte';
import { fetchHelpContact } from '#lib/api/auth.ts';
import { authState } from '#lib/boot/authState.svelte.ts';
import { db, toMirrorPrompt } from '#lib/sync/db.ts';
import { engine } from '#lib/sync/engine.ts';
import { putPrompt } from '#lib/sync/mirror.ts';
import { getOffered, listPile } from '#lib/sync/prompts.ts';
import { rememberAuth, type CachedAuth } from '#lib/sync/session.ts';
import { makePrompt } from '#lib/sync/test-helpers.ts';
import { strings } from '#lib/strings.ts';

/**
 * The tab bar is the elder's whole map of the app (§2), so what is in it is load-bearing.
 *
 * The fifth tab is a property of the *person*, not of the screen: a Journaler who also reads a
 * sibling's journal always has it, and one who does not never sees it appear (§10).
 */

vi.mock('$app/state', () => ({ page: { url: new URL('http://localhost/home') } }));
vi.mock('$app/paths', () => import('#lib/testing/appPaths.ts').then((m) => m.appPaths()));
vi.mock('$app/navigation', () => ({ afterNavigate: vi.fn(), goto: vi.fn() }));
vi.mock('#lib/sync/engine.ts', () => ({
	engine: { syncNow: vi.fn(() => Promise.resolve()), subscribe: vi.fn(() => () => {}) }
}));
vi.mock('#lib/sync/api.ts', () => ({ syncPull: vi.fn(), syncPush: vi.fn() }));
// Real by default (delegates to the actual mirror-backed implementation) so every existing
// test keeps exercising the real read path; the race test below overrides one call at a time
// via `mockImplementationOnce`/`mockResolvedValueOnce` to force a specific resolution order.
vi.mock('#lib/sync/prompts.ts', async (importOriginal) => {
	const actual = await importOriginal<typeof import('#lib/sync/prompts.ts')>();
	return { ...actual, listPile: vi.fn(actual.listPile), getOffered: vi.fn(actual.getOffered) };
});
vi.mock('#lib/api/auth.ts', () => ({
	fetchHelpContact: vi.fn(),
	fetchMe: vi.fn(() =>
		Promise.resolve({
			id: 'mary',
			display_name: 'Mary',
			is_steward: false,
			email: null,
			phone: null
		})
	),
	logout: vi.fn(),
	saveMyEmail: vi.fn()
}));
// `guardShell`'s network fallback, only reached when a test mounts with no remembered session
// (see "renders four tabs when there is no remembered session to read grants from" below) —
// every other test here seeds one and never touches this.
vi.mock('#lib/api/journals.ts', () => ({
	listJournals: vi.fn(() =>
		Promise.resolve([{ id: 'j-mary', journaler_person_id: 'mary', journaler_display_name: 'Mary' }])
	)
}));

const children = createRawSnippet(() => ({ render: () => '<p>screen</p>' }));

async function seedJournaler(hasGrants: boolean, isSteward = false): Promise<void> {
	await rememberAuth(db, {
		status: { setup_complete: true, signed_in: true },
		person_id: 'mary',
		journal_id: 'j-mary',
		is_steward: isSteward,
		display_name: 'Mary',
		has_grants: hasGrants,
		default_surface: null
	});
}

describe('the journaler tab bar', () => {
	beforeEach(async () => {
		vi.clearAllMocks();
		vi.mocked(fetchHelpContact).mockRejectedValue(new Error('offline'));
		await db.entries.clear();
		await db.meta.clear();
		// `authState` is module-level and outlives any one test — without this, a case that ran
		// earlier and published facts would still be sitting there for this one to read.
		authState.set(null);
	});

	it('hides Family for a writer with nothing to read', async () => {
		await seedJournaler(false);

		mount(JournalerLayout, { props: { children } });

		expect(await screen.findByTestId('tab-home')).toBeInTheDocument();
		expect(screen.getByTestId('tab-write')).toBeInTheDocument();
		expect(screen.getByTestId('tab-questions')).toBeInTheDocument();
		expect(screen.getByTestId('tab-journal')).toBeInTheDocument();
		expect(screen.queryByTestId('tab-family')).toBeNull();
	});

	it('shows Family, pointing at the feed, for a writer who also reads', async () => {
		await seedJournaler(true);

		mount(JournalerLayout, { props: { children } });

		const family = await screen.findByTestId('tab-family');
		expect(family).toHaveTextContent(strings.journaler.tabFamily);
		expect(family).toHaveAttribute('href', '/feed');
		// Same treatment as its siblings — a fifth tab must not read as a different kind of thing.
		expect(family.className).toContain('min-h-touch-lg');
	});

	it('renders four tabs when there is no remembered session to read grants from', async () => {
		mount(JournalerLayout, { props: { children } });

		expect(await screen.findByTestId('tab-home')).toBeInTheDocument();
		expect(screen.queryByTestId('tab-family')).toBeNull();
	});

	it('renders a header search link', async () => {
		await seedJournaler(false);

		mount(JournalerLayout, { props: { children } });

		const search = await screen.findByTestId('journaler-search');
		expect(search).toHaveAttribute('href', '/find');
		// The tab bar itself is untouched — search lives in the header, not as a sixth tab.
		expect(screen.getByTestId('tab-home')).toBeInTheDocument();
		expect(screen.getByTestId('tab-write')).toBeInTheDocument();
		expect(screen.getByTestId('tab-questions')).toBeInTheDocument();
		expect(screen.getByTestId('tab-journal')).toBeInTheDocument();
		expect(screen.queryByTestId('tab-search')).toBeNull();
	});
});

describe('the admin link for a Steward who writes', () => {
	beforeEach(async () => {
		vi.clearAllMocks();
		vi.mocked(fetchHelpContact).mockRejectedValue(new Error('offline'));
		await db.entries.clear();
		await db.meta.clear();
		authState.set(null);
	});

	it('shows the admin link for a Steward', async () => {
		await seedJournaler(false, true);

		mount(JournalerLayout, { props: { children } });

		const link = await screen.findByTestId('shell-switch-admin');
		expect(link).toHaveAttribute('href', '/admin');
		expect(link).toHaveTextContent(strings.shellSwitch.admin);
	});

	it("hides it for an ordinary writer — a pure Journaler's header is untouched", async () => {
		await seedJournaler(false, false);

		mount(JournalerLayout, { props: { children } });

		await screen.findByTestId('tab-home');
		expect(screen.queryByTestId('shell-switch-admin')).toBeNull();
	});

	it('offers admin but not the feed — the Family tab already reaches it', async () => {
		await seedJournaler(true, true);

		mount(JournalerLayout, { props: { children } });

		expect(await screen.findByTestId('shell-switch-admin')).toHaveAttribute('href', '/admin');
		expect(screen.queryByTestId('shell-switch-feed')).toBeNull();
		expect(screen.getByTestId('tab-family')).toBeInTheDocument();
	});
});

describe('the help footer (§14)', () => {
	beforeEach(async () => {
		vi.clearAllMocks();
		await db.entries.clear();
		await db.meta.clear();
		authState.set(null);
		await seedJournaler(false);
	});

	it('renders a tel: link, at least 48px tall, when a phone is configured', async () => {
		vi.mocked(fetchHelpContact).mockResolvedValue({ steward_name: 'Sam', phone: '555-0101' });

		mount(JournalerLayout, { props: { children } });

		const link = await screen.findByRole('link', { name: strings.journaler.needHelpCall('Sam') });
		expect(link).toHaveAttribute('href', 'tel:555-0101');
		expect(link.className).toContain('min-h-touch');
	});

	it('degrades to plain text with no tel: link when there is no phone', async () => {
		vi.mocked(fetchHelpContact).mockResolvedValue({ steward_name: 'Sam', phone: null });

		mount(JournalerLayout, { props: { children } });

		const footer = await screen.findByTestId('help-footer');
		expect(footer).toHaveTextContent(strings.journaler.needHelpNoPhone('Sam'));
		expect(footer.querySelector('a[href^="tel:"]')).toBeNull();
	});

	it('never blocks the rest of the screen when the fetch fails', async () => {
		vi.mocked(fetchHelpContact).mockRejectedValue(new Error('offline'));

		mount(JournalerLayout, { props: { children } });

		// Something else on the shell finishes mounting first, proving the rejection was reached.
		await screen.findByTestId('tab-home');
		expect(screen.queryByTestId('help-footer')).toBeNull();
	});

	it('treats an empty-string phone the same as no phone at all', async () => {
		// `{#if help.phone}` is a truthiness check, so '' takes the same falsy branch as null —
		// this pins that an empty string from the backend degrades rather than rendering a bare
		// `href="tel:"` link.
		vi.mocked(fetchHelpContact).mockResolvedValue({ steward_name: 'Sam', phone: '' });

		mount(JournalerLayout, { props: { children } });

		const footer = await screen.findByTestId('help-footer');
		expect(footer).toHaveTextContent(strings.journaler.needHelpNoPhone('Sam'));
		expect(footer.querySelector('a[href^="tel:"]')).toBeNull();
	});
});

describe('the Questions tab badge', () => {
	beforeEach(async () => {
		vi.clearAllMocks();
		vi.mocked(fetchHelpContact).mockRejectedValue(new Error('offline'));
		await db.entries.clear();
		await db.prompts.clear();
		await db.meta.clear();
		authState.set(null);
	});

	it('renders no badge at zero, mirror holds only reservoir prompts', async () => {
		await seedJournaler(false);
		await putPrompt(
			db,
			makePrompt({ id: 'p-1', journal_id: 'j-mary', author_person_id: null, state: 'pile' })
		);

		mount(JournalerLayout, { props: { children } });

		await screen.findByTestId('tab-home');
		expect(screen.queryByTestId('questions-badge')).toBeNull();
	});

	it('renders the count, with the sr-only sentence present exactly once', async () => {
		await seedJournaler(false);
		await putPrompt(
			db,
			makePrompt({ id: 'p-1', journal_id: 'j-mary', author_person_id: 'ruth', state: 'pile' })
		);
		await putPrompt(
			db,
			makePrompt({ id: 'p-2', journal_id: 'j-mary', author_person_id: 'ruth', state: 'snoozed' })
		);

		mount(JournalerLayout, { props: { children } });

		expect(await screen.findByTestId('questions-badge')).toHaveTextContent('2');
		expect(screen.getAllByText(strings.journaler.questionsWaiting(2))).toHaveLength(1);
	});

	it('updates on a sync tick without a navigation', async () => {
		// `ConflictNotice`, rendered by this same layout, also subscribes to the engine — so the
		// mock has to fan a tick out to every listener, not just the badge's, or whichever
		// component subscribed last silently wins the shared mock.
		const listeners: ((state: 'idle' | 'syncing' | 'offline') => void)[] = [];
		vi.mocked(engine.subscribe).mockImplementation((listener) => {
			listeners.push(listener);
			return () => {};
		});
		await seedJournaler(false);
		await putPrompt(
			db,
			makePrompt({ id: 'p-1', journal_id: 'j-mary', author_person_id: 'ruth', state: 'pile' })
		);

		mount(JournalerLayout, { props: { children } });
		expect(await screen.findByTestId('questions-badge')).toHaveTextContent('1');

		await putPrompt(
			db,
			makePrompt({ id: 'p-2', journal_id: 'j-mary', author_person_id: 'ruth', state: 'pile' })
		);
		for (const listener of listeners) listener('idle');

		await waitFor(() => {
			expect(screen.getByTestId('questions-badge')).toHaveTextContent('2');
		});
	});

	it('shows no badge and does not crash for a Viewer with no journal of their own', async () => {
		await rememberAuth(db, {
			status: { setup_complete: true, signed_in: true },
			person_id: 'ruth',
			journal_id: null,
			is_steward: false,
			display_name: 'Ruth',
			has_grants: true,
			default_surface: null
		});

		mount(JournalerLayout, { props: { children } });

		// This shell is gated on has_own_journal, which a pure Viewer never has: nothing renders,
		// and in particular nothing throws trying to query a null journal id.
		await new Promise((resolveTick) => setTimeout(resolveTick, 0));
		expect(screen.queryByTestId('questions-badge')).toBeNull();
		expect(screen.queryByTestId('tab-home')).toBeNull();
	});

	it('lets a slower first read clobber a faster second read — no in-flight guard on refreshWaiting', async () => {
		// Characterizes a known, unfixed gap (see implement-handoff.md "highest-risk areas"):
		// `refreshWaiting()` is fired un-awaited from both `onMount` and every `engine.subscribe`
		// tick, with nothing to stop an older in-flight read from overwriting `waiting` after a
		// newer one has already landed. Here the onMount-triggered read is forced to resolve
		// *after* a sync-tick read that fires while it is still in flight — so the badge briefly
		// shows the correct, newer count and then regresses to the stale one. This pins the
		// current (buggy) behavior; once an in-flight guard lands, this test should be rewritten
		// to assert the count stays at 2.
		const listeners: ((state: 'idle' | 'syncing' | 'offline') => void)[] = [];
		vi.mocked(engine.subscribe).mockImplementation((listener) => {
			listeners.push(listener);
			return () => {};
		});
		await seedJournaler(false);

		const stale = [
			toMirrorPrompt(
				makePrompt({ id: 'p-1', journal_id: 'j-mary', author_person_id: 'ruth', state: 'pile' })
			)
		];
		const fresh = [
			...stale,
			toMirrorPrompt(
				makePrompt({ id: 'p-2', journal_id: 'j-mary', author_person_id: 'ruth', state: 'pile' })
			)
		];
		vi.mocked(getOffered).mockResolvedValue(undefined);
		// Call #1 (onMount's own read): slow — a real 60ms delay comfortably wider than
		// `waitFor`'s 1ms poll below — sees only the 1-question snapshot.
		vi.mocked(listPile).mockImplementationOnce(async () => {
			await new Promise((r) => setTimeout(r, 60));
			return stale;
		});
		// Call #2 (the sync tick's read, fired while call #1 is still in flight): fast, sees
		// the newer 2-question snapshot.
		vi.mocked(listPile).mockResolvedValueOnce(fresh);

		mount(JournalerLayout, { props: { children } });
		await screen.findByTestId('tab-home');
		// A tight poll interval, not the default ~50ms: at the default interval the first check
		// can land after call #1's own 60ms delay has already elapsed, which would let it finish
		// before the tick ever fires and defeat the race entirely.
		await waitFor(() => expect(listPile).toHaveBeenCalledTimes(1), { interval: 1 });

		// Fire the sync tick while call #1 (the slow onMount read) is still unresolved.
		for (const listener of listeners) listener('idle');
		await waitFor(() => expect(listPile).toHaveBeenCalledTimes(2), { interval: 1 });

		// The fast, later-issued call lands first and correctly shows the newer count...
		await waitFor(
			() => {
				expect(screen.getByTestId('questions-badge')).toHaveTextContent('2');
			},
			{ interval: 1 }
		);

		// ...but the slow, earlier-issued call is still in flight and clobbers it back down
		// once it finally resolves — proving there is no guard against out-of-order resolution.
		await waitFor(
			() => {
				expect(screen.getByTestId('questions-badge')).toHaveTextContent('1');
			},
			{ timeout: 1000 }
		);
	});
});

describe('the foreground refresh (§ viewer-becomes-journaler phase 3)', () => {
	beforeEach(async () => {
		vi.clearAllMocks();
		vi.mocked(fetchHelpContact).mockRejectedValue(new Error('offline'));
		await db.entries.clear();
		await db.meta.clear();
		authState.set(null);
	});

	it('grows the Family tab when a grant arrives', async () => {
		await seedJournaler(false);
		const initial: CachedAuth = {
			status: { setup_complete: true, signed_in: true },
			person_id: 'mary',
			journal_id: 'j-mary',
			is_steward: false,
			display_name: 'Mary',
			has_grants: false,
			default_surface: null
		};
		authState.set(initial);

		mount(JournalerLayout, { props: { children } });

		await screen.findByTestId('tab-home');
		expect(screen.queryByTestId('tab-family')).toBeNull();

		// A refresh discovering a new grant while the app is open — never a relaunch, never a
		// second mount.
		authState.set({ ...initial, has_grants: true });

		await waitFor(() => {
			expect(screen.getByTestId('tab-family')).toBeInTheDocument();
		});
	});

	it('seeds from Dexie when nothing was published', async () => {
		// `authState.current` is null (the beforeEach above), so the tab bar's four-plus-one
		// facts have to come from `onMount`'s Dexie seed alone — the same offline-hard-refresh
		// case the docstring on that seed names.
		await seedJournaler(true);

		mount(JournalerLayout, { props: { children } });

		expect(await screen.findByTestId('tab-family')).toBeInTheDocument();
		expect(screen.getByTestId('tab-home')).toBeInTheDocument();
		expect(screen.getByTestId('tab-write')).toBeInTheDocument();
		expect(screen.getByTestId('tab-questions')).toBeInTheDocument();
		expect(screen.getByTestId('tab-journal')).toBeInTheDocument();
	});

	it('keeps a fresher boot publish that lands while the Dexie seed is still in flight', async () => {
		// `onMount`'s IIFE reads `authState.current === null` *synchronously*, then awaits
		// `readAuth(db)`. If the root layout's `identity()` publishes while that read is still in
		// flight, the seed comes back holding the *older* row — so it re-checks after the await
		// rather than only before it, and stands down. Without that second check the elder would
		// watch a tab they can already see disappear again, with no action of their own. Here the
		// stale Dexie row (no grants) is seeded first, and a fresher `authState.set`
		// (grants: true) lands synchronously right after mount, before the seed's `readAuth`
		// promise can resolve.
		await seedJournaler(false);

		mount(JournalerLayout, { props: { children } });
		// Fires synchronously, before the onMount IIFE's `await readAuth(db)` has resolved — Dexie
		// reads always cross at least one microtask, so this lands first in program order.
		authState.set({
			status: { setup_complete: true, signed_in: true },
			person_id: 'mary',
			journal_id: 'j-mary',
			is_steward: false,
			display_name: 'Mary',
			has_grants: true,
			default_surface: null
		});

		await screen.findByTestId('tab-home');
		expect(screen.getByTestId('tab-family')).toBeInTheDocument();

		// The seed's own `readAuth(db)` resolves with the older, no-grants row and discards it:
		// the tab stays put. A poll rather than a single assertion, so a regression that clobbers
		// it a tick later still fails here.
		await new Promise((tick) => setTimeout(tick, 50));
		expect(screen.getByTestId('tab-family')).toBeInTheDocument();
	});
});
