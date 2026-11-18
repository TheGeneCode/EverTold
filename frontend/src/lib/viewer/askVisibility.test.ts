import { describe, expect, it } from 'vitest';
import { askVisibilityOptions } from '#lib/viewer/askVisibility.ts';

describe('askVisibilityOptions', () => {
	it('puts public first', () => {
		const options = askVisibilityOptions('Ruth');

		expect(options[0].value).toBe('public');
		expect(options[1].value).toBe('private');
	});

	it('the private option names the journaler, never the word "private"', () => {
		const options = askVisibilityOptions('Ruth');

		expect(options[1].label).toContain('Ruth');
		expect(options[1].hint).toContain('Ruth');
		expect(options[1].label.toLowerCase()).not.toContain('private');
		expect(options[1].hint.toLowerCase()).not.toContain('private');
	});

	it('an empty journaler name still returns two well-formed options rather than throwing', () => {
		// A loading-state gap, not a real person -- callers pass `journal.journaler_display_name`
		// before that has resolved. The function has no guard clause, so an empty string is
		// interpolated as-is; pinning that it degrades to slightly odd copy ("Just  and you")
		// instead of crashing the ask screen mid-render.
		const options = askVisibilityOptions('');

		expect(options).toHaveLength(2);
		expect(options[1].label).toBe('Just  and you');
	});

	it('carries a name with apostrophes and unicode through untouched', () => {
		const options = askVisibilityOptions("Renée O'Malley 家族");

		expect(options[1].label).toContain("Renée O'Malley 家族");
		expect(options[1].hint).toContain("Renée O'Malley 家族");
	});

	it('is a pure function: two calls with the same name return equal but distinct option objects', () => {
		// `AskVisibilityChoice` re-derives `options` on every render via `$derived`, so this
		// runs on every keystroke of an unrelated field re-rendering the parent. It must never
		// memoize into a shared mutable array a later caller (a different journal) could corrupt.
		const first = askVisibilityOptions('Mary');
		const second = askVisibilityOptions('Alan');

		expect(first).not.toBe(second);
		expect(first[1].label).toContain('Mary');
		expect(second[1].label).toContain('Alan');
		expect(first[1].label).not.toContain('Alan');
	});
});
