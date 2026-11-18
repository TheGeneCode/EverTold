import { describe, expect, it } from 'vitest';
import { parseYear, UNDATED, yearEnd, yearStart } from '#lib/journaler/fields.ts';

/**
 * `parseYear` is the single gate standing between a half-typed year and a saved date
 * (`fields.ts`: "a half-typed year must never be saved"). No test file existed for this module
 * before this phase's QA pass, so this covers the boundary matrix from the handoff plus the
 * `yearStart`/`yearEnd` padding it feeds.
 */
describe('parseYear', () => {
	it.each([
		['1975', 1975],
		[' 1975 ', 1975],
		['\t1975\n', 1975],
		['0000', 0],
		['0001', 1],
		['9999', 9999]
	])('parses %j as %j', (text, expected) => {
		expect(parseYear(text)).toBe(expected);
	});

	it.each([
		['999', 'below the 4-digit minimum'],
		['19', 'two digits'],
		['01975', 'five digits with a leading zero'],
		['10000', 'five digits'],
		['1975.0', 'a decimal'],
		['1e3', 'exponential notation'],
		['-100', 'a negative number'],
		['-0000', 'a negative zero'],
		['', 'empty'],
		['   ', 'whitespace only'],
		['abcd', 'non-numeric'],
		['19 75', 'internal whitespace after trim'],
		['１９７５', 'full-width unicode digits']
	])('rejects %j (%s)', (text) => {
		expect(parseYear(text)).toBeNull();
	});
});

describe('yearStart / yearEnd', () => {
	it('expands a 4-digit year to its full span', () => {
		expect(yearStart(1975)).toBe('1975-01-01');
		expect(yearEnd(1975)).toBe('1975-12-31');
	});

	it('pads a short year to 4 digits', () => {
		expect(yearStart(7)).toBe('0007-01-01');
		expect(yearEnd(7)).toBe('0007-12-31');
	});

	it('pads year zero', () => {
		expect(yearStart(0)).toBe('0000-01-01');
		expect(yearEnd(0)).toBe('0000-12-31');
	});

	it('leaves a 5-digit year unpadded rather than truncating it', () => {
		expect(yearStart(99999)).toBe('99999-01-01');
	});

	// parseYear's regex rejects any '-' so a negative number can only reach yearStart/yearEnd via
	// a direct (non-picker) caller. padStart does not treat the sign specially, so it pads before
	// the digits rather than after the sign — documenting the malformed output rather than
	// asserting it is correct.
	it('produces a malformed date string for a negative year (no runtime guard)', () => {
		expect(yearStart(-5)).toBe('00-5-01-01');
	});
});

describe('UNDATED', () => {
	it('has no precision, no dates, and no era label', () => {
		expect(UNDATED).toEqual({
			occurred_precision: 'unknown',
			occurred_start: null,
			occurred_end: null,
			era_label: null
		});
	});
});
