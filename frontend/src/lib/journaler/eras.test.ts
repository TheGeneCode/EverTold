import { describe, expect, it } from 'vitest';
import { eraShortcuts } from '#lib/journaler/eras.ts';

// A fixed clock keeps every expectation stable regardless of when the suite runs.
const NOW = new Date('2026-07-20');

describe('eraShortcuts without a birth year', () => {
	it('falls back to eight decades, newest first', () => {
		const shortcuts = eraShortcuts(null, NOW);
		expect(shortcuts).toHaveLength(8);
		expect(shortcuts[0]).toEqual({ label: 'The 2020s', startYear: 2020, endYear: 2029 });
	});

	it('falls back for a birth year in the future', () => {
		const shortcuts = eraShortcuts(2099, NOW);
		expect(shortcuts[0].label).toBe('The 2020s');
	});
});

describe('eraShortcuts with a birth year', () => {
	it('builds life stages anchored on the birth year', () => {
		const shortcuts = eraShortcuts(1945, NOW);
		expect(shortcuts[0]).toEqual({
			label: 'Childhood (1945–1957)',
			startYear: 1945,
			endYear: 1957
		});
	});

	it('clips a stage that would otherwise end in the future', () => {
		const shortcuts = eraShortcuts(2010, NOW);
		const teens = shortcuts.find((stage) => stage.label.startsWith('Teens'));
		expect(teens?.endYear).toBe(2026);
	});

	it('drops stages that lie entirely in the future', () => {
		const shortcuts = eraShortcuts(2020, NOW);
		expect(shortcuts.some((stage) => stage.label.startsWith('Married years'))).toBe(false);
		expect(shortcuts.some((stage) => stage.label.startsWith('Childhood'))).toBe(true);
	});
});
