import { fireEvent, render, screen } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { makeGroup, makeHit, makeResult } from '$lib/search/test-helpers';

/**
 * The two route wrappers around `SearchScreen`. Their whole job is which reading view a hit
 * points at (see the doc comments on the `+page.svelte` files themselves), so that is the only
 * thing worth a spec here — everything else is `SearchScreen.svelte.test.ts`'s job.
 */

vi.mock('$app/state', () => ({ page: { url: new URL('http://localhost/search') } }));
vi.mock('$app/paths', () => ({
	resolve: (path: string, params?: Record<string, string>) => {
		const withoutGroup = path.replace(/\/\(.*?\)/, '');
		return params?.id ? withoutGroup.replace('[id]', params.id) : withoutGroup;
	}
}));
vi.mock('$lib/search/run', () => ({ runSearch: vi.fn() }));

import { runSearch } from '$lib/search/run';
import ViewerSearchPage from '../../routes/(viewer)/search/+page.svelte';
import JournalerFindPage from '../../routes/(journaler)/find/+page.svelte';

async function doSearch(query: string): Promise<void> {
	await fireEvent.input(screen.getByTestId('search-input'), { target: { value: query } });
	await fireEvent.click(screen.getByTestId('search-submit'));
}

describe('the search route wrappers', () => {
	beforeEach(() => {
		vi.clearAllMocks();
		localStorage.clear();
		vi.mocked(runSearch).mockResolvedValue(
			makeResult({ groups: [makeGroup({ hits: [makeHit({ entry_id: 'e1' })] })] })
		);
	});

	it('viewer search page links to the viewer reading view', async () => {
		render(ViewerSearchPage);

		await doSearch('ruth');

		const hit = await screen.findByTestId('search-hit');
		expect(hit.getAttribute('href')).toMatch(/^\/read\//);
	});

	it('journaler find page links to the journaler entry view', async () => {
		render(JournalerFindPage);

		await doSearch('ruth');

		const hit = await screen.findByTestId('search-hit');
		expect(hit.getAttribute('href')).toMatch(/^\/entries\//);
	});
});
