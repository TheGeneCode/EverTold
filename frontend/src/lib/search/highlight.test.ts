import { describe, expect, it } from 'vitest';
import { ELLIPSIS, MAX_TOKENS, makeSnippet, markAll, terms } from '$lib/search/highlight';

/**
 * The same table as `backend/tests/test_search_highlight.py` and the tokeniser half of
 * `test_search_query.py`. Both suites cover the same cases on purpose: if one goes green and
 * the other does not, the port has drifted and a reader's snippet is about to highlight the
 * wrong word after a reconnect.
 */

describe('markAll', () => {
	it('finds every occurrence', () => {
		expect(markAll('Ruth and Ruth', ['ruth'])).toEqual([
			[0, 4],
			[9, 13]
		]);
	});

	it('merges overlapping spans', () => {
		expect(markAll('Ruthie', ['ruth', 'ruthie'])).toEqual([[0, 6]]);
	});

	it('is case-insensitive', () => {
		expect(markAll('RUTH', ['ruth'])).toEqual([[0, 4]]);
	});

	it('ignores an empty term', () => {
		expect(markAll('Ruth', ['', 'ruth'])).toEqual([[0, 4]]);
	});

	it('merges spans that only touch at a shared edge', () => {
		expect(markAll('ruthann', ['ruth', 'ann'])).toEqual([[0, 7]]);
	});

	it('produces one span per hit for a duplicated term', () => {
		expect(markAll('Ruth and Ruth', ['ruth', 'ruth'])).toEqual([
			[0, 4],
			[9, 13]
		]);
	});

	it('finds every occurrence of a single-character term', () => {
		expect(markAll('a cat sat', ['a'])).toEqual([
			[0, 1],
			[3, 4],
			[7, 8]
		]);
	});

	it('merges substring terms regardless of list order', () => {
		expect(markAll('Ruthie', ['ruth', 'ruthie'])).toEqual(markAll('Ruthie', ['ruthie', 'ruth']));
	});

	it('returns nothing when no term appears', () => {
		expect(markAll('a quiet afternoon', ['ruth'])).toEqual([]);
	});

	it('marks a term that itself contains an astral character', () => {
		// `local.ts` seeds `highlightTerms` with the raw typed phrase, not only the tokenised
		// words — so a query like "🎂 ruth" can produce a literal-phrase term that carries an
		// emoji inside it. JS strings are already UTF-16, so this should just work; the Python
		// port needs `to_utf16` to reach the same offsets (see `test_to_utf16_mark_spans_an_astral_character`
		// in `backend/tests/test_search_highlight.py`) — this is the number the two must agree on.
		expect(markAll('🎂 ruth', ['🎂 ruth'])).toEqual([[0, 7]]);
	});
});

describe('makeSnippet', () => {
	it('windows around the first match', () => {
		const body = 'a '.repeat(200) + 'ruth ' + 'b '.repeat(200);
		const snippet = makeSnippet(body, ['ruth']);
		expect(snippet.text).toContain('ruth');
		expect(snippet.text.startsWith(ELLIPSIS)).toBe(true);
		expect(snippet.text.endsWith(ELLIPSIS)).toBe(true);
		expect(snippet.marks.length).toBeGreaterThan(0);
		for (const [start, end] of snippet.marks) {
			expect(snippet.text.slice(start, end).toLowerCase()).toBe('ruth');
		}
	});

	it('returns the opening when nothing matched', () => {
		const body = 'a '.repeat(200);
		const snippet = makeSnippet(body, ['ruth']);
		expect(snippet.marks).toEqual([]);
		expect(snippet.text.startsWith(ELLIPSIS)).toBe(false);
		expect(snippet.text.endsWith(ELLIPSIS)).toBe(true);
		// The opening of the body, not a window from somewhere in the middle of it.
		const opening = snippet.text.slice(0, -ELLIPSIS.length);
		expect(body.trim().startsWith(opening)).toBe(true);
	});

	it('collapses whitespace', () => {
		const snippet = makeSnippet('one\n\ntwo   three\tfour', ['two']);
		expect(snippet.text).not.toContain('\n');
		expect(snippet.text).not.toContain('  ');
	});

	it.each([
		['short', 'short'],
		['a '.repeat(300), 'a'],
		['ruth is cool', 'ruth'],
		['a b c ruth', 'ruth'],
		// One 500-char word with no space to snap a window to. Without the clamps in
		// makeSnippet the word-boundary widening skips straight past the match and the snippet
		// comes back with no marks at all.
		['x'.repeat(250) + 'ruth' + 'y'.repeat(250), 'ruth']
	])('keeps marks inside the text (%#)', (body, term) => {
		const snippet = makeSnippet(body, [term]);
		expect(snippet.marks.length).toBeGreaterThan(0);
		for (const [start, end] of snippet.marks) {
			expect(start).toBeGreaterThanOrEqual(0);
			expect(end).toBeGreaterThan(start);
			expect(end).toBeLessThanOrEqual(snippet.text.length);
			expect(snippet.text.slice(start, end).toLowerCase()).toBe(term.toLowerCase());
		}
	});

	it('marks slice back to the term across many body/term pairs', () => {
		for (let index = 0; index < 20; index += 1) {
			const term = `word${index}`;
			const body = `${'filler '.repeat(index * 7)}${term}${' tail'.repeat(index * 3)}`;
			const snippet = makeSnippet(body, [term]);
			expect(snippet.marks.length).toBeGreaterThan(0);
			for (const [start, end] of snippet.marks) {
				expect(snippet.text.slice(start, end).toLowerCase()).toBe(term);
			}
		}
	});

	it('handles astral characters before the match', () => {
		// UTF-16 code units, not code points: these marks are consumed by `String.slice`, so an
		// emoji ahead of the match must leave them still covering the match. The server converts
		// its code-point offsets to this same basis before they reach the wire.
		const body = `🎂🎉 ${'x '.repeat(50)}ruth${' y'.repeat(50)}`;
		const snippet = makeSnippet(body, ['ruth']);
		expect(snippet.marks.length).toBeGreaterThan(0);
		for (const [start, end] of snippet.marks) {
			expect(snippet.text.slice(start, end).toLowerCase()).toBe('ruth');
		}
	});

	it('returns a short body unchanged when nothing matched', () => {
		const snippet = makeSnippet('short entry text', ['ruth']);
		expect(snippet.text).toBe('short entry text');
		expect(snippet.text).not.toContain(ELLIPSIS);
		expect(snippet.marks).toEqual([]);
	});

	it('handles an empty body', () => {
		expect(makeSnippet('', ['ruth'])).toEqual({ text: '', marks: [] });
	});

	it('handles a whitespace-only body', () => {
		expect(makeSnippet('   \n\t  ', ['ruth'])).toEqual({ text: '', marks: [] });
	});

	it('handles a term longer than the body', () => {
		const snippet = makeSnippet('hi', ['a much longer search phrase than the body']);
		expect(snippet.text).toBe('hi');
		expect(snippet.marks).toEqual([]);
	});

	it('keeps the match inside the window at radius zero', () => {
		const snippet = makeSnippet('a b c ruth d e f', ['ruth'], 0);
		expect(snippet.text.toLowerCase()).toContain('ruth');
		expect(snippet.marks.length).toBeGreaterThan(0);
		for (const [start, end] of snippet.marks) {
			expect(snippet.text.slice(start, end).toLowerCase()).toBe('ruth');
		}
	});
});

describe('terms', () => {
	it('splits on punctuation and lowercases, matching the Python tokeniser', () => {
		expect(terms("mum's 60th - Ruth!")).toEqual(['mum', 's', '60th', 'ruth']);
	});

	it('caps at MAX_TOKENS', () => {
		const query = Array.from({ length: 20 }, (_, index) => `word${index}`).join(' ');
		expect(terms(query)).toHaveLength(MAX_TOKENS);
	});

	it.each([
		[12, 12],
		[13, 12]
	])('caps %i tokens at %i', (count, expected) => {
		const query = Array.from({ length: count }, (_, index) => `word${index}`).join(' ');
		expect(terms(query)).toHaveLength(expected);
	});

	it('keeps unicode letters — a family is not English-only', () => {
		expect(terms('café Müller')).toEqual(['café', 'müller']);
	});

	it('treats a year typed alone as a token', () => {
		expect(terms('1972')).toEqual(['1972']);
	});

	it('drops the underscore, like `[^\\W_]` does', () => {
		expect(terms('a_b')).toEqual(['a', 'b']);
	});

	it('returns nothing for punctuation-only input', () => {
		expect(terms('!!! ...')).toEqual([]);
	});

	it('returns nothing for an empty query', () => {
		expect(terms('')).toEqual([]);
	});
});
