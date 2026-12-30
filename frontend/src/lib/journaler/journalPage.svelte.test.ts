import { render as mount, screen, within } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import JournalPage from '../../routes/(journaler)/journal/+page.svelte';
import { db } from '#lib/sync/db.ts';
import { putEntry } from '#lib/sync/mirror.ts';
import { rememberAuth } from '#lib/sync/session.ts';
import { makeEntry } from '#lib/sync/test-helpers.ts';
import { strings } from '#lib/strings.ts';

const location = vi.hoisted(() => ({ url: new URL('http://localhost/journal') }));

vi.mock('$app/state', () => ({ page: location }));
vi.mock('$app/navigation', () => ({ goto: vi.fn() }));
vi.mock('$app/paths', () => import('#lib/testing/appPaths.ts').then((m) => m.appPaths()));
vi.mock('#lib/sync/engine.ts', () => ({
	engine: { syncNow: vi.fn(() => Promise.resolve()), subscribe: vi.fn(() => () => {}) }
}));
vi.mock('#lib/sync/api.ts', () => ({ syncPull: vi.fn(), syncPush: vi.fn() }));

describe('My Journal cards', () => {
	beforeEach(async () => {
		location.url = new URL('http://localhost/journal');
		await db.entries.clear();
		await db.meta.clear();
		await rememberAuth(db, {
			status: { setup_complete: true, signed_in: true },
			person_id: 'mary',
			journal_id: 'journal-1',
			is_steward: false,
			display_name: 'Mary',
			has_grants: false,
			default_surface: null
		});
	});

	it.each(['draft', 'published'] as const)(
		'offers both reading and changing on a %s story',
		async (status) => {
			await putEntry(db, makeEntry({ status }));

			mount(JournalPage);

			const card = within(await screen.findByTestId('journal-entry'));
			expect(card.getByRole('link', { name: strings.journal.open })).toHaveAttribute(
				'href',
				'/entries/entry-1'
			);
			expect(card.getByRole('link', { name: strings.journal.edit })).toHaveAttribute(
				'href',
				'/entries/entry-1/edit'
			);
		}
	);

	it('points each card at its own story', async () => {
		await putEntry(db, makeEntry({ id: 'entry-1', title: 'The lake' }));
		await putEntry(db, makeEntry({ id: 'entry-2', title: 'The orchard' }));

		mount(JournalPage);

		const cards = await screen.findAllByTestId('journal-entry');
		const hrefs = Object.fromEntries(
			cards.map((card) => [
				within(card).getByRole('heading').textContent,
				within(card).getByTestId('journal-entry-edit').getAttribute('href')
			])
		);
		expect(hrefs).toEqual({
			'The lake': '/entries/entry-1/edit',
			'The orchard': '/entries/entry-2/edit'
		});
	});

	it('offers only putting back in the trash, never changing', async () => {
		location.url = new URL('http://localhost/journal?view=trash');
		await putEntry(db, makeEntry({ deleted_at: '2026-01-02T00:00:00Z' }));

		mount(JournalPage);

		expect(await screen.findByTestId('entry-restore')).toBeInTheDocument();
		expect(screen.queryByTestId('journal-entry-edit')).toBeNull();
	});
});
