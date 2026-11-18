import { fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import SearchScreen from '#lib/components/SearchScreen.svelte';
import { entryHeading, memoryDateSummary } from '#lib/journaler/entryDisplay.ts';
import { makeGroup, makeHit, makeResult } from '#lib/search/test-helpers.ts';
import { EMPTY_RESULT, type SearchHit } from '#lib/search/types.ts';
import { strings } from '#lib/strings.ts';

/**
 * The one search screen both shells render — see `SearchScreen.svelte`'s own doc comment.
 * `runSearch` already owns the server/device fallback and the 401 rethrow (covered in
 * `run.test.ts`); this spec is only about what the screen does with whatever it is handed.
 */

vi.mock('$app/state', () => ({ page: { url: new URL('http://localhost/search') } }));
vi.mock('#lib/search/run.ts', () => ({ runSearch: vi.fn() }));

import { runSearch } from '#lib/search/run.ts';

const RECENT_KEY = 'evertold:recent-searches';

const baseProps = {
	readHref: (hit: SearchHit) => `/read/${hit.entry_id}`,
	homeHref: '/feed',
	homeLabel: 'Back to Home'
};

async function setUrl(url: string): Promise<void> {
	// Cast past the ambient `$app/state` type: the real `page.url` is on a literal-union route
	// type, but this module is mocked above, so the object here is really the plain mutable stub
	// the mock returns.
	const mod = (await import('$app/state')) as unknown as { page: { url: URL } };
	mod.page.url = new URL(url);
}

async function doSearch(query: string): Promise<void> {
	await fireEvent.input(screen.getByTestId('search-input'), { target: { value: query } });
	await fireEvent.click(screen.getByTestId('search-submit'));
}

describe('SearchScreen', () => {
	beforeEach(async () => {
		vi.clearAllMocks();
		localStorage.clear();
		vi.mocked(runSearch).mockResolvedValue(makeResult());
		await setUrl('http://localhost/search');
	});

	it('searches on submit', async () => {
		const user = userEvent.setup();
		render(SearchScreen, { props: baseProps });

		await user.type(screen.getByTestId('search-input'), '  ruth  ');
		await user.click(screen.getByTestId('search-submit'));

		await waitFor(() => expect(runSearch).toHaveBeenCalledTimes(1));
		expect(runSearch).toHaveBeenCalledWith('ruth');
	});

	it('does not search per keystroke', async () => {
		const user = userEvent.setup();
		render(SearchScreen, { props: baseProps });

		await user.type(screen.getByTestId('search-input'), 'hello');

		expect(runSearch).not.toHaveBeenCalled();
	});

	it('renders a hit card', async () => {
		const hit = makeHit();
		vi.mocked(runSearch).mockResolvedValue(makeResult({ groups: [makeGroup({ hits: [hit] })] }));
		render(SearchScreen, { props: baseProps });

		await doSearch('ruth');

		const card = await screen.findByTestId('search-hit');
		expect(card).toHaveTextContent(entryHeading(hit));
		expect(card).toHaveTextContent(hit.snippet.text);
		expect(card).toHaveTextContent(memoryDateSummary(hit));
	});

	it('links a hit with the query', async () => {
		render(SearchScreen, { props: baseProps });

		await doSearch('ruth');

		const hit = await screen.findByTestId('search-hit');
		expect(hit).toHaveAttribute('href', expect.stringMatching(/\?q=ruth$/));
	});

	it('shows the device chip', async () => {
		vi.mocked(runSearch).mockResolvedValue(makeResult({ source: 'device' }));
		render(SearchScreen, { props: baseProps });

		await doSearch('ruth');

		expect(await screen.findByTestId('search-source')).toHaveTextContent(
			strings.search.sourceDevice
		);
	});

	it('hides the chip for server results', async () => {
		vi.mocked(runSearch).mockResolvedValue(makeResult({ source: 'server' }));
		render(SearchScreen, { props: baseProps });

		await doSearch('ruth');

		await screen.findByTestId('search-hit');
		expect(screen.queryByTestId('search-source')).toBeNull();
	});

	it('shows the truncation note', async () => {
		vi.mocked(runSearch).mockResolvedValue(makeResult({ truncated: true }));
		render(SearchScreen, { props: baseProps });

		await doSearch('ruth');

		expect(await screen.findByTestId('search-truncated')).toHaveTextContent(
			strings.search.truncated
		);
	});

	it('empty state names the query', async () => {
		vi.mocked(runSearch).mockResolvedValue(makeResult({ groups: [] }));
		render(SearchScreen, { props: baseProps });

		await doSearch('ruth');

		const empty = await screen.findByTestId('search-empty');
		expect(empty).toHaveTextContent(strings.search.noResults('ruth'));
		expect(empty).toHaveTextContent(strings.search.noResultsHint);
		expect(empty.querySelector('a')).toHaveAttribute('href', '/feed');
	});

	it('names and shows the query that was really searched, not the markup typed', async () => {
		// Both sources strip markup and report what they searched in `query`; the screen adopts
		// that, so the empty state cannot name words the search ignored and the box shows what the
		// app is looking for rather than leaving an elder to guess why the answer looks wrong.
		vi.mocked(runSearch).mockResolvedValue(makeResult({ query: 'blah', groups: [] }));
		render(SearchScreen, { props: baseProps });

		await doSearch('<b>blah</b>');

		const empty = await screen.findByTestId('search-empty');
		expect(empty).toHaveTextContent(strings.search.noResults('blah'));
		expect(screen.getByTestId('search-input')).toHaveValue('blah');
	});

	it('leaves the box alone when nothing was stripped from the query', async () => {
		vi.mocked(runSearch).mockResolvedValue(makeResult({ query: 'ruth', groups: [] }));
		render(SearchScreen, { props: baseProps });

		await doSearch('ruth');

		await screen.findByTestId('search-empty');
		expect(screen.getByTestId('search-input')).toHaveValue('ruth');
	});

	it('falls back to what was typed when there was nothing to search for', async () => {
		// `runSearch` answers markup-only and punctuation-only queries with `EMPTY_RESULT`, whose
		// `query` is empty. Naming that would print "Nothing here mentions" and two empty quotes.
		vi.mocked(runSearch).mockResolvedValue(EMPTY_RESULT);
		render(SearchScreen, { props: baseProps });

		await doSearch('<b></b>');

		const empty = await screen.findByTestId('search-empty');
		expect(empty).toHaveTextContent(strings.search.noResults('<b></b>'));
		expect(screen.getByTestId('search-input')).toHaveValue('<b></b>');
	});

	it('empty state renders a query containing markup as literal characters', async () => {
		// Angle brackets are characters everywhere in this app, never markup — the server half of
		// the same contract is `test_search_marks_are_integer_pairs_not_markup`. A lone `<b>` has
		// nothing left once markup is stripped, so it is the query that really does reach the
		// empty state raw, which makes it the one that could render as an element.
		vi.mocked(runSearch).mockResolvedValue(EMPTY_RESULT);
		render(SearchScreen, { props: baseProps });

		await doSearch('<b>');

		const empty = await screen.findByTestId('search-empty');
		expect(empty.textContent).toContain('<b>');
		expect(empty.querySelector('b')).toBeNull();
	});

	it('shows recent searches before any result', async () => {
		localStorage.setItem(RECENT_KEY, JSON.stringify(['ruth', 'wedding']));
		render(SearchScreen, { props: baseProps });

		expect(await screen.findAllByTestId('search-recent')).toHaveLength(2);
	});

	it('hides recent searches once results exist', async () => {
		localStorage.setItem(RECENT_KEY, JSON.stringify(['ruth', 'wedding']));
		render(SearchScreen, { props: baseProps });
		await screen.findAllByTestId('search-recent');

		await doSearch('ruth');

		await screen.findByTestId('search-hit');
		expect(screen.queryAllByTestId('search-recent')).toHaveLength(0);
	});

	it('re-searches from a recent button', async () => {
		localStorage.setItem(RECENT_KEY, JSON.stringify(['ruth', 'wedding']));
		render(SearchScreen, { props: baseProps });

		const [first] = await screen.findAllByTestId('search-recent');
		await fireEvent.click(first);

		await waitFor(() => expect(runSearch).toHaveBeenCalledWith('ruth'));
	});

	it('re-running a recent search that stored raw markup strips it again without double effects', async () => {
		// `rememberSearch` stores the raw typed text, markup and all — the recent list is a
		// verbatim shortcut, not a preview of what was searched. Tapping it must feed that raw
		// text through the same `runSearch` path a fresh submission takes, not a pre-stripped
		// or already-adopted version of it.
		localStorage.setItem(RECENT_KEY, JSON.stringify(['<b>ruth</b>']));
		vi.mocked(runSearch).mockResolvedValue(makeResult({ query: 'ruth', groups: [] }));
		render(SearchScreen, { props: baseProps });

		const [first] = await screen.findAllByTestId('search-recent');
		await fireEvent.click(first);

		await waitFor(() => expect(runSearch).toHaveBeenCalledWith('<b>ruth</b>'));
		const empty = await screen.findByTestId('search-empty');
		expect(empty).toHaveTextContent(strings.search.noResults('ruth'));
		expect(screen.getByTestId('search-input')).toHaveValue('ruth');
	});

	it('clears recent searches', async () => {
		localStorage.setItem(RECENT_KEY, JSON.stringify(['ruth', 'wedding']));
		render(SearchScreen, { props: baseProps });
		await screen.findAllByTestId('search-recent');

		await fireEvent.click(screen.getByTestId('search-recent-clear'));

		await waitFor(() => expect(screen.queryAllByTestId('search-recent')).toHaveLength(0));
		expect(localStorage.getItem(RECENT_KEY)).toBeNull();
	});

	it('runs a q param on mount', async () => {
		await setUrl('http://localhost/find?q=ruth');
		render(SearchScreen, { props: baseProps });

		await waitFor(() => expect(runSearch).toHaveBeenCalledWith('ruth'));
	});

	it('shows the draft badge only when asked', async () => {
		vi.mocked(runSearch).mockResolvedValue(
			makeResult({ groups: [makeGroup({ hits: [makeHit({ status: 'draft' })] })] })
		);

		const withBadge = render(SearchScreen, { props: { ...baseProps, showDraftBadge: true } });
		await doSearch('ruth');
		expect(await screen.findByTestId('search-badge-draft')).toBeInTheDocument();
		withBadge.unmount();

		render(SearchScreen, { props: baseProps });
		await doSearch('ruth');
		await screen.findByTestId('search-hit');
		expect(screen.queryByTestId('search-badge-draft')).toBeNull();
	});

	it('clears busy after a rejected search', async () => {
		vi.mocked(runSearch).mockRejectedValue(new Error('offline'));
		render(SearchScreen, { props: baseProps });

		await doSearch('ruth');

		const submit = await screen.findByTestId('search-submit');
		await waitFor(() => expect(submit).not.toBeDisabled());
		expect(submit).toHaveTextContent(strings.search.submit);
		expect(screen.getByTestId('search-error')).toBeInTheDocument();
	});

	it('does not search a blank or whitespace-only submission', async () => {
		render(SearchScreen, { props: baseProps });

		await fireEvent.input(screen.getByTestId('search-input'), { target: { value: '   ' } });
		await fireEvent.click(screen.getByTestId('search-submit'));

		expect(runSearch).not.toHaveBeenCalled();
		expect(screen.queryByTestId('search-hit')).toBeNull();
		expect(screen.queryByTestId('search-empty')).toBeNull();
	});

	it('a failed search is still remembered in the recent list', async () => {
		// `rememberSearch` runs before the try/catch in `search()`, so a query that goes on to
		// fail is saved exactly like one that succeeds — this pins that as intended rather than
		// leaving it to be "discovered" the next time someone reads the source.
		vi.mocked(runSearch).mockRejectedValue(new Error('offline'));
		render(SearchScreen, { props: baseProps });

		await doSearch('ruth');
		await screen.findByTestId('search-error');

		expect(localStorage.getItem(RECENT_KEY)).toBe(JSON.stringify(['ruth']));
	});

	it('recovers from a failed search into a normal result on the next submit', async () => {
		vi.mocked(runSearch).mockRejectedValueOnce(new Error('offline'));
		render(SearchScreen, { props: baseProps });

		await doSearch('ruth');
		await screen.findByTestId('search-error');

		vi.mocked(runSearch).mockResolvedValue(makeResult());
		await doSearch('ruth');

		await screen.findByTestId('search-hit');
		expect(screen.queryByTestId('search-error')).toBeNull();
	});

	it('ignores a stale response when two searches overlap', async () => {
		// The button's `disabled` attribute only paints on the next tick, so a fast double-tap —
		// or a manual submit racing the `?q=` run on mount — really can put two searches in
		// flight. Whichever settles last would otherwise win, and here the *older* one settles
		// last: "mary" answers first, then the stale "ruth" response arrives. The screen must
		// keep Mary's results, and keep the `?q=` on them saying "mary", because results and the
		// query they are labelled with drifting apart is how a reader lands on a highlight for a
		// word they never typed.
		let resolveFirst!: (value: ReturnType<typeof makeResult>) => void;
		let resolveSecond!: (value: ReturnType<typeof makeResult>) => void;
		vi.mocked(runSearch)
			.mockImplementationOnce(() => new Promise((resolve) => (resolveFirst = resolve)))
			.mockImplementationOnce(() => new Promise((resolve) => (resolveSecond = resolve)));

		render(SearchScreen, { props: baseProps });
		const form = screen.getByTestId('search-input').closest('form') as HTMLFormElement;

		await fireEvent.input(screen.getByTestId('search-input'), { target: { value: 'ruth' } });
		await fireEvent.submit(form);

		await fireEvent.input(screen.getByTestId('search-input'), { target: { value: 'mary' } });
		await fireEvent.submit(form);

		expect(runSearch).toHaveBeenCalledTimes(2);

		// The newer search answers first, as the faster of the two often would.
		resolveSecond(
			makeResult({
				query: 'mary',
				groups: [makeGroup({ hits: [makeHit({ entry_id: 'mary-hit' })] })]
			})
		);
		await waitFor(() =>
			expect(screen.getByTestId('search-hit')).toHaveAttribute(
				'href',
				expect.stringMatching(/^\/read\/mary-hit/)
			)
		);

		// The older search's response lands late and is dropped on the floor.
		resolveFirst(
			makeResult({
				query: 'ruth',
				groups: [makeGroup({ hits: [makeHit({ entry_id: 'ruth-hit' })] })]
			})
		);
		await vi.waitFor(() => expect(screen.getByTestId('search-hit')).toBeInTheDocument());

		expect(screen.getByTestId('search-hit')).toHaveAttribute(
			'href',
			expect.stringMatching(/^\/read\/mary-hit\?q=mary$/)
		);
		// And the spinner stopped when the search that is on screen finished, not before.
		expect(screen.getByTestId('search-submit')).not.toBeDisabled();
	});

	it('keeps a title highlight when the stored title has leading whitespace', async () => {
		// `title_marks` are offsets into the title exactly as stored, but `entryHeading` trims —
		// so rendering the trimmed heading with the raw offsets would shift every mark. "  Ruth"
		// trims to "Ruth" (length 4) and a valid mark of [2,6] would then be out of range, which
		// `Marked` drops on purpose: the emphasis would vanish with no error anywhere.
		// The snippet carries its own mark by default, so it is blanked here to isolate the
		// title's — otherwise a passing `<mark>` count from the snippet would mask a regression.
		const hit = makeHit({
			title: '  Ruth',
			title_marks: [[2, 6]],
			snippet: { text: 'no match text here', marks: [] }
		});
		vi.mocked(runSearch).mockResolvedValue(makeResult({ groups: [makeGroup({ hits: [hit] })] }));
		render(SearchScreen, { props: baseProps });

		await doSearch('ruth');

		const card = await screen.findByTestId('search-hit');
		const marks = card.querySelectorAll('mark');
		expect(marks).toHaveLength(1);
		expect(marks[0]).toHaveTextContent('Ruth');
	});

	it('marks nothing in the untitled fallback, which is authored copy', async () => {
		// A hit with no title of its own gets `strings.journal.untitled` as a heading. Any marks
		// the result carried indexed the empty title, so none of them can describe this string —
		// placing them here would emphasise letters nobody searched for.
		const hit = makeHit({
			title: null,
			title_marks: [[0, 4]],
			snippet: { text: 'no match text here', marks: [] }
		});
		vi.mocked(runSearch).mockResolvedValue(makeResult({ groups: [makeGroup({ hits: [hit] })] }));
		render(SearchScreen, { props: baseProps });

		await doSearch('ruth');

		const card = await screen.findByTestId('search-hit');
		expect(card).toHaveTextContent(strings.journal.untitled);
		expect(card.querySelectorAll('mark')).toHaveLength(0);
	});
});
