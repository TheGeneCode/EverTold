import { fireEvent, render as mount, screen, waitFor } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import FeedPage from '../../routes/(viewer)/feed/+page.svelte';
import { db } from '#lib/sync/db.ts';
import { engine } from '#lib/sync/engine.ts';
import { MIRROR_WINDOW, putJournals } from '#lib/sync/mirror.ts';
import { rememberAuth } from '#lib/sync/session.ts';
import { makeEntry, makeJournal } from '#lib/sync/test-helpers.ts';
import { readSeenRev } from '#lib/viewer/readState.ts';
import { strings } from '#lib/strings.ts';

vi.mock('$app/paths', () => import('#lib/testing/appPaths.ts').then((m) => m.appPaths()));
vi.mock('#lib/sync/engine.ts', () => ({
	engine: { syncNow: vi.fn(() => Promise.resolve()), subscribe: vi.fn(() => () => {}) }
}));

const VIEWER = 'viewer-person';
const MARY = makeJournal({
	id: 'j-mary',
	journaler_person_id: 'mary',
	journaler_display_name: 'Mary'
});

async function seedViewer(): Promise<void> {
	await rememberAuth(db, {
		status: { setup_complete: true, signed_in: true },
		person_id: VIEWER,
		journal_id: null,
		is_steward: false,
		display_name: 'Ruth',
		has_grants: true,
		default_surface: null
	});
}

async function putOwnEntry(id: string, rev: number): Promise<void> {
	await db.entries.put({
		...makeEntry({ id, journal_id: 'j-mine', status: 'published', rev }),
		is_deleted: 0,
		is_conflict: 0
	});
}

async function putMaryEntry(id: string, rev: number): Promise<void> {
	await db.entries.put({
		...makeEntry({ id, journal_id: 'j-mary', status: 'published', rev }),
		is_deleted: 0,
		is_conflict: 0
	});
}

describe('the family feed', () => {
	beforeEach(async () => {
		await db.entries.clear();
		await db.journals.clear();
		await db.meta.clear();
	});

	it('shows the loading state, then an offline error when there is no session', async () => {
		mount(FeedPage);

		expect(await screen.findByTestId('feed-error')).toHaveTextContent(strings.errors.offline);
	});

	it('renders the empty state with a way into the one journal there is', async () => {
		await seedViewer();
		await putJournals(db, [MARY]);

		mount(FeedPage);

		const empty = await screen.findByTestId('feed-empty');
		expect(empty).toHaveTextContent(strings.viewer.feedEmpty);
		expect(screen.getByText(strings.viewer.feedEmptyHint('Mary'))).toBeInTheDocument();
	});

	it('renders a fresh family entry as new, with a badge and a count', async () => {
		await seedViewer();
		await putJournals(db, [MARY]);
		await putMaryEntry('m1', 5);

		mount(FeedPage);

		await screen.findByTestId('feed-list');
		expect(screen.getByTestId('feed-item-new')).toBeInTheDocument();
		expect(screen.getByTestId('feed-new-count')).toHaveTextContent(strings.viewer.feedNewBadge(1));
	});

	it('does not let the reader’s own writing mark a sibling’s memory as seen', async () => {
		// Visit 1: only the viewer's own journal has synced so far (a real ordering — their own
		// journal was pulled first, the newly granted sibling journal's entries arrive on a
		// later cycle). The own entry never appears in the feed, but it holds the highest rev
		// this device has ever mirrored.
		await seedViewer();
		await putJournals(db, [makeJournal({ id: 'j-mine', journaler_person_id: VIEWER })]);
		await putOwnEntry('mine-1', 10);

		const firstVisit = mount(FeedPage);
		await screen.findByTestId('feed-empty');
		// Nothing was shown, so nothing is remembered as seen.
		expect(await readSeenRev(db)).toBe(0);
		firstVisit.unmount();

		// Visit 2: Mary's journal and her entry arrive. Her rev (3) was stamped before the
		// viewer's own rev-10 write, so it is lower — and they have genuinely never seen it.
		await putJournals(db, [makeJournal({ id: 'j-mine', journaler_person_id: VIEWER }), MARY]);
		await putMaryEntry('m1', 3);

		mount(FeedPage);
		await screen.findByTestId('feed-list');

		expect(screen.getByTestId('feed-item-new')).toBeInTheDocument();
		expect(screen.getByTestId('feed-new-count')).toHaveTextContent(strings.viewer.feedNewBadge(1));
	});

	it('clears the badge once the reader has actually looked', async () => {
		await seedViewer();
		await putJournals(db, [MARY]);
		await putMaryEntry('m1', 5);

		const firstVisit = mount(FeedPage);
		await screen.findByTestId('feed-list');
		await vi.waitFor(async () => expect(await readSeenRev(db)).toBe(5));
		firstVisit.unmount();

		mount(FeedPage);

		await screen.findByTestId('feed-list');
		expect(screen.queryByTestId('feed-item-new')).toBeNull();
		expect(screen.queryByTestId('feed-new-count')).toBeNull();
	});
	it('windows the list, counts and withholds an unseen memory below the window, and widens on tap', async () => {
		await seedViewer();
		await putJournals(db, [MARY]);
		// 50 newest-written entries with high revs fill the window; the oldest-written one sits
		// below it with the lowest rev, so a naive highestRev watermark would mark it seen.
		for (let i = 0; i < MIRROR_WINDOW; i++) {
			await db.entries.put({
				...makeEntry({
					id: `m${String(i).padStart(2, '0')}`,
					journal_id: 'j-mary',
					status: 'published',
					rev: 100 + i,
					created_at: new Date(Date.UTC(2026, 5, 1, 0, 0, i)).toISOString()
				}),
				is_deleted: 0,
				is_conflict: 0
			});
		}
		await db.entries.put({
			...makeEntry({
				id: 'below',
				journal_id: 'j-mary',
				status: 'published',
				rev: 2,
				created_at: '2026-01-01T00:00:00Z'
			}),
			is_deleted: 0,
			is_conflict: 0
		});

		mount(FeedPage);

		await screen.findByTestId('feed-list');
		expect(screen.getAllByTestId('feed-item')).toHaveLength(MIRROR_WINDOW);
		expect(screen.getByTestId('feed-new-count')).toHaveTextContent(
			strings.viewer.feedNewBadge(MIRROR_WINDOW + 1)
		);
		await vi.waitFor(async () => expect(await readSeenRev(db)).toBe(1));

		await fireEvent.click(screen.getByTestId('feed-show-older'));

		await vi.waitFor(() =>
			expect(screen.getAllByTestId('feed-item')).toHaveLength(MIRROR_WINDOW + 1)
		);
		expect(screen.queryByTestId('feed-show-older')).toBeNull();
		await vi.waitFor(async () => expect(await readSeenRev(db)).toBe(100 + MIRROR_WINDOW - 1));
	});

	it('a memory shared while this screen is open arrives without a reload', async () => {
		// Home reads the mirror at mount, and that read races the pull the boot fired a moment
		// ago — so an entry whose audience was just widened to this reader lands on the device
		// but not on the screen. `engine.subscribe` is what closes that gap.
		const listeners: Array<(state: 'idle' | 'syncing' | 'offline') => void> = [];
		vi.mocked(engine.subscribe).mockImplementation((listener) => {
			listeners.push(listener);
			return () => {};
		});
		await seedViewer();
		await putJournals(db, [MARY]);

		mount(FeedPage);
		await screen.findByTestId('feed-empty');

		await putMaryEntry('m-widened', 9);
		listeners.forEach((listener) => listener('idle'));

		await waitFor(() => expect(screen.getByTestId('feed-list')).toBeInTheDocument());
	});
});
