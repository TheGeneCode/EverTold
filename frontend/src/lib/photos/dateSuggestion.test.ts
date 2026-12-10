import { describe, expect, it } from 'vitest';
import { UNDATED, type MemoryDate } from '#lib/journaler/fields.ts';
import { suggestMemoryDate } from '#lib/photos/dateSuggestion.ts';

const NOW = new Date(2026, 11, 10, 12, 0, 0);

function daysAgo(n: number): string {
	const d = new Date(NOW.getFullYear(), NOW.getMonth(), NOW.getDate() - n);
	const p = (v: number): string => String(v).padStart(2, '0');
	return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}

describe('suggestMemoryDate', () => {
	it('suggests an exact date for an undated memory and an old photo', () => {
		expect(suggestMemoryDate('1998-06-20', UNDATED, NOW)).toEqual({
			occurred_precision: 'exact',
			occurred_start: '1998-06-20',
			occurred_end: null,
			era_label: null
		});
	});

	it('never overrides an already dated memory', () => {
		const dated: MemoryDate = { ...UNDATED, occurred_precision: 'year' };
		expect(suggestMemoryDate('1998-06-20', dated, NOW)).toBeNull();
	});

	it('treats 59 days as recent and 61 days as suggestible', () => {
		expect(suggestMemoryDate(daysAgo(59), UNDATED, NOW)).toBeNull();
		expect(suggestMemoryDate(daysAgo(61), UNDATED, NOW)).not.toBeNull();
	});

	it('returns null for future, pre-1900 and missing dates', () => {
		expect(suggestMemoryDate('2027-01-01', UNDATED, NOW)).toBeNull();
		expect(suggestMemoryDate('1899-12-31', UNDATED, NOW)).toBeNull();
		expect(suggestMemoryDate(null, UNDATED, NOW)).toBeNull();
	});
});
