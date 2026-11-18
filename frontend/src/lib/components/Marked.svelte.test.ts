import { render } from '@testing-library/svelte';
import { describe, expect, it } from 'vitest';
import Marked from '#lib/components/Marked.svelte';

/**
 * `Marked` slices `text` on `marks` and wraps each slice in `<mark>` as a real DOM node — never
 * `{@html}`. The offsets it is handed come from two independent highlighters describing text
 * that may have since been edited, so a bad mark must degrade to plain text rather than throw
 * or corrupt the string.
 */

describe('Marked', () => {
	it('renders unmarked text verbatim', () => {
		const { container } = render(Marked, { props: { text: 'Ruth', marks: [] } });
		expect(container.querySelectorAll('mark')).toHaveLength(0);
		expect(container.textContent).toBe('Ruth');
	});

	it('wraps each range', () => {
		const { container } = render(Marked, {
			props: {
				text: 'Ruth and Ruth',
				marks: [
					[0, 4],
					[9, 13]
				]
			}
		});
		const marks = container.querySelectorAll('mark');
		expect(marks).toHaveLength(2);
		for (const mark of marks) expect(mark.textContent).toBe('Ruth');
	});

	it('does not introduce whitespace', () => {
		const { container } = render(Marked, { props: { text: 'wedding', marks: [[0, 3]] } });
		expect(container.textContent).toBe('wedding');
	});

	it('ignores out-of-range marks', () => {
		const { container } = render(Marked, { props: { text: 'Ruth', marks: [[0, 99]] } });
		expect(container.querySelectorAll('mark')).toHaveLength(0);
		expect(container.textContent).toBe('Ruth');
	});

	it('ignores overlapping marks', () => {
		const { container } = render(Marked, {
			props: {
				text: 'Ruth',
				marks: [
					[0, 4],
					[2, 4]
				]
			}
		});
		expect(container.querySelectorAll('mark')).toHaveLength(1);
		expect(container.textContent).toBe('Ruth');
	});

	it('never renders raw HTML', () => {
		const { container } = render(Marked, {
			props: { text: '<img src=x onerror=1>', marks: [] }
		});
		expect(container.innerHTML).toContain('&lt;img');
		expect(container.querySelector('img')).toBeNull();
	});

	it('renders adjacent marks as two touching <mark>s with no gap between them', () => {
		// [0,4] then [4,8]: `start < cursor` is false (4 is not < 4), so this is the one
		// back-to-back case the guard is meant to let through rather than merge or drop.
		const { container } = render(Marked, {
			props: {
				text: 'RuthMary',
				marks: [
					[0, 4],
					[4, 8]
				]
			}
		});
		const marks = container.querySelectorAll('mark');
		expect(marks).toHaveLength(2);
		expect(marks[0].textContent).toBe('Ruth');
		expect(marks[1].textContent).toBe('Mary');
		expect(container.textContent).toBe('RuthMary');
	});

	it('drops a mark that arrives out of order behind an earlier one', () => {
		// The second range starts before the cursor left by the first, which is what the
		// `start < cursor` guard exists to catch on unsorted input, not just on overlap.
		const { container } = render(Marked, {
			props: {
				text: 'Ruth and Mary',
				marks: [
					[9, 13],
					[0, 4]
				]
			}
		});
		const marks = container.querySelectorAll('mark');
		expect(marks).toHaveLength(1);
		expect(marks[0].textContent).toBe('Mary');
		expect(container.textContent).toBe('Ruth and Mary');
	});

	it('drops a zero-length mark', () => {
		const { container } = render(Marked, { props: { text: 'Ruth', marks: [[2, 2]] } });
		expect(container.querySelectorAll('mark')).toHaveLength(0);
		expect(container.textContent).toBe('Ruth');
	});

	it('drops a reversed mark (end before start)', () => {
		const { container } = render(Marked, { props: { text: 'Ruth', marks: [[3, 1]] } });
		expect(container.querySelectorAll('mark')).toHaveLength(0);
		expect(container.textContent).toBe('Ruth');
	});

	it('drops a mark with a negative start', () => {
		const { container } = render(Marked, { props: { text: 'Ruth', marks: [[-1, 3]] } });
		expect(container.querySelectorAll('mark')).toHaveLength(0);
		expect(container.textContent).toBe('Ruth');
	});

	it('keeps a mark whose end lands exactly on text.length', () => {
		const { container } = render(Marked, { props: { text: 'Ruth', marks: [[0, 4]] } });
		const marks = container.querySelectorAll('mark');
		expect(marks).toHaveLength(1);
		expect(marks[0].textContent).toBe('Ruth');
	});

	it('renders nothing for empty text even with marks supplied', () => {
		const { container } = render(Marked, { props: { text: '', marks: [[0, 1]] } });
		expect(container.querySelectorAll('mark')).toHaveLength(0);
		expect(container.textContent).toBe('');
	});

	it('slices correctly around an astral character (surrogate pair)', () => {
		// 🎉 is two UTF-16 code units. Offsets are code units (per the component's own doc
		// comment), so a mark landing after it must start at index 2, not 1 — starting at 1
		// would bisect the surrogate pair.
		const text = '🎉Ruth';
		const { container } = render(Marked, { props: { text, marks: [[2, 6]] } });
		const marks = container.querySelectorAll('mark');
		expect(marks).toHaveLength(1);
		expect(marks[0].textContent).toBe('Ruth');
		expect(container.textContent).toBe(text);
	});
});
