/**
 * The highlighter, ported from `backend/src/evertold/search/highlight.py`.
 *
 * Two implementations of one algorithm is a cost paid on purpose. The alternative is the
 * server and the device disagreeing about where a match begins — which surfaces as a snippet
 * that emphasises the wrong word the moment a reader comes back online, on the same screen,
 * for the same query. The Python test table is copied into `highlight.test.ts` so both are
 * pinned to the same cases; change one, change both.
 *
 * One deliberate difference: offsets here are UTF-16 code units, because that is what
 * `String.prototype.slice` consumes and the marks exist to be sliced with. Python indexes by
 * code point, so a body with an emoji in it would put the two out of step — the server
 * converts its offsets to UTF-16 before they reach the wire (`highlight.to_utf16`) so both
 * sources hand this renderer the same kind of number.
 */
import type { Mark, Snippet } from '#lib/search/types.ts';

/** How much text either side of the first match a snippet carries. */
export const SNIPPET_RADIUS = 90;

/**
 * The character a trimmed snippet ends or begins with. A real ellipsis, not three dots:
 * a screen reader says "ellipsis" once instead of "dot dot dot".
 */
export const ELLIPSIS = '…';

/** Longer than any query a person types, matching `MAX_TOKENS` in `search/query.py`. */
export const MAX_TOKENS = 12;

/**
 * Runs of word characters, the port of `_TOKEN_RE` in `search/query.py`.
 *
 * Spelled `[\p{L}\p{N}]` rather than the Python `[^\W_]`, because JavaScript's `\w` is ASCII
 * even under the `u` flag — `[^\W_]` here would tokenise "café" as "caf". Letters and numbers
 * with no underscore is what the Python class actually means, so this says it directly.
 */
const TOKEN_RE = /[\p{L}\p{N}]+/gu;

/**
 * Tag-shaped runs, the port of `_MARKUP_RE` in `search/query.py` — see that comment for why
 * each piece is there, in particular why a quoted run is consumed whole.
 */
const MARKUP_RE = /<\s*(?:\/?\s*[A-Za-z]|[!?])(?:"[^"]*"|'[^']*'|[^<>"'])*>/g;

/**
 * `query` with tag-shaped runs removed, the port of `query.without_markup`.
 *
 * See that docstring for why: markup is never what somebody is searching for, and left in it
 * both contributes tag names as AND terms the server cannot satisfy and makes this file's
 * `markAll` emphasise every letter "b" in a body it is handed.
 */
export function stripMarkup(query: string): string {
	return query.replace(MARKUP_RE, ' ');
}

/** The words in `query`, lowercased and capped. The port of `query.tokens`. */
export function terms(query: string): string[] {
	return (stripMarkup(query).match(TOKEN_RE) ?? [])
		.map((token) => token.toLowerCase())
		.slice(0, MAX_TOKENS);
}

/**
 * Every case-insensitive occurrence of any term, merged where they overlap.
 *
 * Overlaps are real: searching "ruth ruthie" marks "Ruthie" twice from index 0, and two
 * <mark> elements starting at the same offset would nest and double-emphasise. Merging
 * keeps the output a flat, sorted list of disjoint ranges.
 */
export function markAll(text: string, searchTerms: readonly string[]): Mark[] {
	const lowered = text.toLowerCase();
	const spans: Mark[] = [];
	for (const term of searchTerms) {
		if (!term) continue;
		const needle = term.toLowerCase();
		let start = lowered.indexOf(needle);
		while (start !== -1) {
			spans.push([start, start + needle.length]);
			start = lowered.indexOf(needle, start + 1);
		}
	}

	if (spans.length === 0) return [];
	spans.sort((left, right) => left[0] - right[0] || left[1] - right[1]);
	const merged: Mark[] = [spans[0]];
	for (const [start, end] of spans.slice(1)) {
		const [lastStart, lastEnd] = merged[merged.length - 1];
		if (start <= lastEnd) merged[merged.length - 1] = [lastStart, Math.max(lastEnd, end)];
		else merged.push([start, end]);
	}
	return merged;
}

/**
 * A window of `text` around its first match, with the marks re-based into that window.
 *
 * With no match at all, the opening of the text is returned unmarked rather than nothing:
 * a result found by title still has to show *something* of its body, and an empty card
 * would read as a bug.
 *
 * The window is widened to word boundaries so a snippet never begins or ends mid-word,
 * and an ellipsis is added on whichever side was actually cut. Whitespace is collapsed
 * first — a body with hard-wrapped paragraphs would otherwise produce a snippet that is
 * mostly newlines, and `entryPreview` on the client already collapses for the same reason.
 */
export function makeSnippet(
	text: string,
	searchTerms: readonly string[],
	radius: number = SNIPPET_RADIUS
): Snippet {
	const collapsed = collapseWhitespace(text);
	const marks = markAll(collapsed, searchTerms);

	if (marks.length === 0) {
		if (collapsed.length <= radius * 2) return { text: collapsed, marks: [] };
		const cut = backToSpace(collapsed, radius * 2);
		return { text: `${collapsed.slice(0, cut).trimEnd()}${ELLIPSIS}`, marks: [] };
	}

	const [firstStart, firstEnd] = marks[0];
	// Word-boundary widening is a nicety; keeping the match inside the window is not. A body
	// that is one enormous unbroken word has no space to snap to, and an unclamped snap would
	// skip clean past the very match the snippet exists to show — leaving a window with no
	// marks at all. The clamps cost a mid-word edge in that case and never lose the match.
	const start = Math.min(forwardToSpace(collapsed, Math.max(0, firstStart - radius)), firstStart);
	const end = Math.max(
		backToSpace(collapsed, Math.min(collapsed.length, firstEnd + radius)),
		firstEnd
	);

	const window = collapsed.slice(start, end);
	const prefix = start > 0 ? ELLIPSIS : '';
	const suffix = end < collapsed.length ? ELLIPSIS : '';
	const shift = prefix.length - start;
	const inside: Mark[] = marks
		.filter(([markStart, markEnd]) => markStart >= start && markEnd <= end)
		.map(([markStart, markEnd]) => [markStart + shift, markEnd + shift]);
	return { text: `${prefix}${window}${suffix}`, marks: inside };
}

/** Every run of whitespace becomes one space, the port of Python's `" ".join(text.split())`. */
function collapseWhitespace(text: string): string {
	const trimmed = text.trim();
	return trimmed === '' ? '' : trimmed.split(/\s+/).join(' ');
}

/** Move `index` forward to just after the next space, so a window starts on a word. */
function forwardToSpace(text: string, index: number): number {
	if (index <= 0) return 0;
	const space = text.indexOf(' ', index);
	return space === -1 ? index : space + 1;
}

/** Move `index` back to the previous space, so a window ends on a word. */
function backToSpace(text: string, index: number): number {
	if (index >= text.length) return text.length;
	// Python's `rfind(" ", 0, index)` searches `[0, index)`; `lastIndexOf` searches back from
	// its argument inclusively, so the search starts one earlier. The guard above is what keeps
	// that from becoming a negative `fromIndex`, which JavaScript would clamp to 0 and match.
	if (index <= 0) return index;
	const space = text.lastIndexOf(' ', index - 1);
	return space === -1 ? index : space;
}
