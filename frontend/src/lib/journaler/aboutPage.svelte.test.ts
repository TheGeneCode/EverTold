import { render as mount, screen } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import AboutPage from '../../routes/(journaler)/about/+page.svelte';
import { db } from '#lib/sync/db.ts';
import { rememberAuth } from '#lib/sync/session.ts';
import { makeFact } from '#lib/sync/test-helpers.ts';

/**
 * `/about` is an elder-facing screen, so the bar is the same as Home and My questions: it opens
 * with no connection at all.
 *
 * The spec sits here rather than beside the route because a `+`-prefixed neighbour is a
 * SvelteKit route file and `*.svelte.test.ts` is not one — see `vite.config.ts`.
 */

vi.mock('#lib/sync/engine.ts', () => ({
	engine: { syncNow: vi.fn(() => Promise.resolve()), subscribe: vi.fn(() => () => {}) }
}));
vi.mock('#lib/sync/api.ts', () => ({ syncPull: vi.fn(), syncPush: vi.fn() }));

const JOURNAL = 'journal-1';

describe('the about screen', () => {
	beforeEach(async () => {
		vi.clearAllMocks();
		await db.facts.clear();
		await db.outbox.clear();
		await db.meta.clear();
		await rememberAuth(db, {
			status: { setup_complete: true, signed_in: true },
			person_id: 'person-1',
			journal_id: JOURNAL,
			is_steward: false,
			display_name: 'Marjorie',
			has_grants: false,
			default_surface: null
		});
	});

	it('about page renders from the mirror with no network', async () => {
		const offline = vi.fn(() => Promise.reject(new TypeError('Failed to fetch')));
		vi.stubGlobal('fetch', offline);
		await db.facts.bulkPut([
			{
				...makeFact({ id: 'f-self', name: 'Marjorie', role: 'self', birth_year: 1942 }),
				is_deleted: 0
			},
			{
				...makeFact({ id: 'f-town', name: 'Dayton', role: 'hometown', kind: 'place' }),
				is_deleted: 0
			},
			{
				...makeFact({ id: 'f-alan', name: 'Alan', relation: 'sibling', birth_year: 1938 }),
				is_deleted: 0
			}
		]);

		mount(AboutPage);

		const known = await screen.findByTestId('about-known');
		expect(known).toHaveTextContent('1942');
		expect(known).toHaveTextContent('Dayton');
		expect(known).toHaveTextContent('Alan (1938)');
		expect(screen.queryByTestId('about-error')).toBeNull();
		expect(screen.queryByTestId('about-loading')).toBeNull();
		// The whole point: nothing on this screen ever asked the network for any of it.
		expect(offline).not.toHaveBeenCalled();

		vi.unstubAllGlobals();
	});

	it('seeds the form from what is already known, so a second visit corrects rather than re-asks', async () => {
		await db.facts.bulkPut([
			{
				...makeFact({ id: 'f-self', name: 'Marjorie', role: 'self', birth_year: 1942 }),
				is_deleted: 0
			}
		]);

		mount(AboutPage);

		const year = (await screen.findByTestId('fact-input-birth')) as HTMLInputElement;
		expect(year.value).toBe('1942');
	});

	it('jumps the form to the slot a Change link names', async () => {
		await db.facts.bulkPut([
			{
				...makeFact({ id: 'f-self', name: 'Marjorie', role: 'self', birth_year: 1942 }),
				is_deleted: 0
			}
		]);

		mount(AboutPage);

		const change = await screen.findByTestId('about-change-children');
		change.click();

		await vi.waitFor(() => expect(screen.getByTestId('fact-slot-children')).toBeInTheDocument());
	});
});
