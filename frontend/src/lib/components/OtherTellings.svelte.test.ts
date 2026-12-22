import { render as mount, screen, waitFor } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import OtherTellings from './OtherTellings.svelte';
import { db, type MirrorEntry } from '#lib/sync/db.ts';
import { engine, type SyncState } from '#lib/sync/engine.ts';
import { putEntry, putJournals } from '#lib/sync/mirror.ts';
import { rememberAuth } from '#lib/sync/session.ts';
import { makeEntry, makeJournal } from '#lib/sync/test-helpers.ts';
import { strings } from '#lib/strings.ts';

vi.mock('$app/paths', () => import('#lib/testing/appPaths.ts').then((m) => m.appPaths()));
vi.mock('#lib/sync/engine.ts', () => ({
	engine: { syncNow: vi.fn(() => Promise.resolve()), subscribe: vi.fn(() => () => {}) }
}));
vi.mock('#lib/sync/api.ts', () => ({ syncPull: vi.fn(), syncPush: vi.fn() }));

const GROUP = 'g';

async function seed(): Promise<void> {
	await rememberAuth(db, {
		status: { setup_complete: true, signed_in: true },
		person_id: 'reader',
		journal_id: null,
		is_steward: false,
		display_name: 'Reader',
		has_grants: true,
		default_surface: null
	});
	await putJournals(db, [
		makeJournal({ id: 'j-mine', journaler_person_id: 'mary', journaler_display_name: 'Mary' }),
		makeJournal({ id: 'j-other', journaler_person_id: 'ruth', journaler_display_name: 'Ruth' })
	]);
}

async function mirrored(id: string): Promise<MirrorEntry> {
	const row = await db.entries.get(id);
	if (row === undefined) throw new Error(`missing ${id}`);
	return row;
}

describe('OtherTellings', () => {
	beforeEach(async () => {
		vi.clearAllMocks();
		await db.entries.clear();
		await db.journals.clear();
		await db.meta.clear();
		await seed();
	});

	it('lists a readable telling with the right route', async () => {
		await putEntry(db, makeEntry({ id: 'e1', journal_id: 'j-mine', telling_group_id: GROUP }));
		await putEntry(
			db,
			makeEntry({
				id: 'e2',
				journal_id: 'j-other',
				status: 'published',
				telling_group_id: GROUP
			})
		);

		mount(OtherTellings, { entry: await mirrored('e1') });

		const link = await screen.findByTestId('other-telling-link');
		expect(link).toHaveAttribute('href', expect.stringContaining('/read/e2'));
		expect(link).toHaveTextContent(strings.tellings.otherTellingLink('Ruth'));
	});

	it("links the reader's own telling to the Journaler page", async () => {
		await putEntry(db, makeEntry({ id: 'e1', journal_id: 'j-other', telling_group_id: GROUP }));
		await putEntry(
			db,
			makeEntry({
				id: 'e2',
				journal_id: 'j-mine',
				status: 'published',
				telling_group_id: GROUP
			})
		);
		await rememberAuth(db, {
			status: { setup_complete: true, signed_in: true },
			person_id: 'mary',
			journal_id: 'j-mine',
			is_steward: false,
			display_name: 'Mary',
			has_grants: false,
			default_surface: null
		});

		mount(OtherTellings, { entry: await mirrored('e1') });

		const link = await screen.findByTestId('other-telling-link');
		expect(link).toHaveAttribute('href', expect.stringContaining('/entries/e2'));
	});

	it('renders nothing alone or without a group', async () => {
		await putEntry(db, makeEntry({ id: 'e1', journal_id: 'j-mine', telling_group_id: GROUP }));
		await putEntry(db, makeEntry({ id: 'e3', journal_id: 'j-mine', status: 'published' }));
		await putEntry(
			db,
			makeEntry({ id: 'e4', journal_id: 'j-other', status: 'published', telling_group_id: null })
		);

		const alone = mount(OtherTellings, { entry: await mirrored('e1') });
		await new Promise((resolve) => setTimeout(resolve, 50));
		expect(screen.queryByTestId('other-tellings')).toBeNull();
		alone.unmount();

		mount(OtherTellings, { entry: await mirrored('e3') });
		await new Promise((resolve) => setTimeout(resolve, 50));
		expect(screen.queryByTestId('other-tellings')).toBeNull();
	});

	it('drops a telling after a pull trashes it', async () => {
		let tick: (state: SyncState) => void = () => {};
		vi.mocked(engine.subscribe).mockImplementation((listener: (state: SyncState) => void) => {
			tick = listener;
			return () => {};
		});
		await putEntry(db, makeEntry({ id: 'e1', journal_id: 'j-mine', telling_group_id: GROUP }));
		await putEntry(
			db,
			makeEntry({ id: 'e2', journal_id: 'j-other', status: 'published', telling_group_id: GROUP })
		);

		mount(OtherTellings, { entry: await mirrored('e1') });
		await screen.findByTestId('other-tellings');

		await putEntry(
			db,
			makeEntry({
				id: 'e2',
				journal_id: 'j-other',
				status: 'published',
				telling_group_id: GROUP,
				deleted_at: '2026-02-01T00:00:00Z',
				rev: 2
			})
		);
		tick('idle');

		await waitFor(() => expect(screen.queryByTestId('other-tellings')).toBeNull());
	});
});
