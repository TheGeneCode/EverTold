import { render, screen } from '@testing-library/svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import HighlightedBody from '#lib/components/HighlightedBody.svelte';

/**
 * `HighlightedBody` had zero coverage of its own before this pass — every existing spec exercised
 * it only indirectly through the reading-view route tests, none of which pass a `query` that
 * actually matches anything. Its own doc comment calls out the two behaviours worth pinning:
 * marks are recomputed fresh from `query` + the *current* `text` (never a stale offset), and the
 * scroll effect only ever moves *to* a match, never away from one.
 */

describe('HighlightedBody', () => {
	let scrollIntoView: ReturnType<typeof vi.spyOn>;

	beforeEach(() => {
		// Spied (not replaced by a second wrapping fn) so `.mock.contexts` records the real
		// element each call landed on `this` — a wrapped `vi.fn()` called from inside the
		// implementation would lose that binding and make the "first mark, not a later one"
		// assertion below pass vacuously.
		scrollIntoView = vi.spyOn(Element.prototype, 'scrollIntoView').mockImplementation(() => {});
	});

	afterEach(() => {
		vi.restoreAllMocks();
	});

	it('renders the full body with no query', () => {
		render(HighlightedBody, { props: { text: 'We saw Ruth at the fair.', testId: 'body' } });

		const body = screen.getByTestId('body');
		expect(body).toHaveTextContent('We saw Ruth at the fair.');
		expect(body.querySelectorAll('mark')).toHaveLength(0);
		expect(scrollIntoView).not.toHaveBeenCalled();
	});

	it('treats a whitespace-only query as no query', () => {
		render(HighlightedBody, {
			props: { text: 'We saw Ruth at the fair.', query: '   ', testId: 'body' }
		});

		expect(screen.getByTestId('body').querySelectorAll('mark')).toHaveLength(0);
		expect(scrollIntoView).not.toHaveBeenCalled();
	});

	it('does not scroll when the query matches nothing in the current text', () => {
		render(HighlightedBody, {
			props: { text: 'We saw Ruth at the fair.', query: 'wedding', testId: 'body' }
		});

		expect(screen.getByTestId('body').querySelectorAll('mark')).toHaveLength(0);
		expect(scrollIntoView).not.toHaveBeenCalled();
	});

	it('marks a case-insensitive match and scrolls the first one into view', () => {
		render(HighlightedBody, {
			props: { text: 'We saw RUTH at the fair.', query: 'ruth', testId: 'body' }
		});

		const marks = screen.getByTestId('body').querySelectorAll('mark');
		expect(marks).toHaveLength(1);
		expect(marks[0]).toHaveTextContent('RUTH');
		expect(scrollIntoView).toHaveBeenCalledTimes(1);
		expect(scrollIntoView).toHaveBeenCalledWith({ block: 'center', behavior: 'auto' });
	});

	it('scrolls the first match, not a later one, when the query hits more than once', () => {
		render(HighlightedBody, {
			props: { text: 'Ruth met Ruth again at the fair.', query: 'ruth', testId: 'body' }
		});

		const marks = screen.getByTestId('body').querySelectorAll('mark');
		expect(marks).toHaveLength(2);
		expect(scrollIntoView).toHaveBeenCalledTimes(1);
		// The spy is installed on the prototype, so `this` inside the mock is the element it was
		// called on — asserting that directly is how "the *first* mark" gets pinned rather than
		// just "a mark somewhere".
		expect(scrollIntoView.mock.contexts[0]).toBe(marks[0]);
	});

	it('recomputes marks from the text on screen rather than trusting a stale offset', () => {
		// No offsets are threaded through this component at all — `query` is a search *term*, and
		// marks are found fresh in whatever `text` is passed. A body that was edited after the
		// search still highlights correctly because there is no stale offset to go wrong.
		render(HighlightedBody, {
			props: { text: 'The wedding was lovely. Ruth wore blue.', query: 'ruth', testId: 'body' }
		});

		const marks = screen.getByTestId('body').querySelectorAll('mark');
		expect(marks).toHaveLength(1);
		expect(marks[0]).toHaveTextContent('Ruth');
	});

	it('preserves paragraph breaks through the highlighting split', () => {
		const text = 'First paragraph.\n\nSecond paragraph about Ruth.';
		render(HighlightedBody, { props: { text, query: 'ruth', testId: 'body' } });

		const body = screen.getByTestId('body');
		expect(body).toHaveClass('whitespace-pre-wrap');
		expect(body.textContent).toBe(text);
	});

	it('renders nothing marked for an empty body even with a query', () => {
		render(HighlightedBody, { props: { text: '', query: 'ruth', testId: 'body' } });

		const body = screen.getByTestId('body');
		expect(body.textContent).toBe('');
		expect(body.querySelectorAll('mark')).toHaveLength(0);
		expect(scrollIntoView).not.toHaveBeenCalled();
	});

	it('ignores a query with no matchable terms (punctuation only)', () => {
		render(HighlightedBody, {
			props: { text: 'We saw Ruth at the fair.', query: '???', testId: 'body' }
		});

		expect(screen.getByTestId('body').querySelectorAll('mark')).toHaveLength(0);
		expect(scrollIntoView).not.toHaveBeenCalled();
	});

	it('reacts to the query changing after mount', async () => {
		const { rerender } = render(HighlightedBody, {
			props: { text: 'We saw Ruth at the fair.', query: '', testId: 'body' }
		});

		expect(screen.getByTestId('body').querySelectorAll('mark')).toHaveLength(0);
		expect(scrollIntoView).not.toHaveBeenCalled();

		await rerender({ text: 'We saw Ruth at the fair.', query: 'ruth', testId: 'body' });

		expect(screen.getByTestId('body').querySelectorAll('mark')).toHaveLength(1);
		expect(scrollIntoView).toHaveBeenCalledTimes(1);
	});

	it('sets the given test id on the body element', () => {
		render(HighlightedBody, {
			props: { text: 'We saw Ruth at the fair.', testId: 'entry-body-read' }
		});

		expect(screen.getByTestId('entry-body-read')).toBeInTheDocument();
	});
});
