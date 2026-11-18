import { describe, expect, it } from 'vitest';
import {
	ageIn,
	ERA_DASH,
	eraRange,
	formatEra,
	isPlausibleBirthYear,
	MAX_PLAUSIBLE_AGE,
	yearWhenAge
} from '#lib/prompts/agemath.ts';

/**
 * The boundaries `backend/tests` pins on the Python twin, asserted here on the port. The
 * fixture (`template.conformance.test.ts`) covers these through `render`; this file covers them
 * directly, so a translation slip names the function it happened in.
 */

describe('ageIn', () => {
	it('ageIn matches the Python boundary cases', () => {
		expect(ageIn(1942, 1972)).toBe(30);
		expect(ageIn(1942, 1941)).toBeNull();
		expect(ageIn(1888, 1912)).toBe(24);
	});

	it('is 0 in the birth year itself, not null', () => {
		expect(ageIn(1942, 1942)).toBe(0);
	});

	it('treats a pre-1900 birth year like any other', () => {
		expect(ageIn(1888, 1988)).toBe(ageIn(1988, 2088));
	});
});

describe('yearWhenAge', () => {
	it('adds the age to the birth year', () => {
		expect(yearWhenAge(1942, 30)).toBe(1972);
		expect(yearWhenAge(1942, 0)).toBe(1942);
	});

	it('refuses a negative or implausible age', () => {
		expect(yearWhenAge(1942, -1)).toBeNull();
		expect(yearWhenAge(1942, MAX_PLAUSIBLE_AGE + 1)).toBeNull();
	});

	it('accepts the top of the plausible band', () => {
		expect(yearWhenAge(1942, MAX_PLAUSIBLE_AGE)).toBe(1942 + MAX_PLAUSIBLE_AGE);
	});
});

describe('eraRange', () => {
	it('spans the calendar years of an age band', () => {
		expect(eraRange(1942, 14, 20)).toEqual([1956, 1962]);
	});

	it('refuses a missing bound', () => {
		expect(eraRange(1942, null, 20)).toBeNull();
		expect(eraRange(1942, 14, null)).toBeNull();
	});

	it('refuses an inverted band rather than swapping it', () => {
		expect(eraRange(1942, 20, 14)).toBeNull();
	});

	it('refuses a negative bound', () => {
		expect(eraRange(1942, -1, 20)).toBeNull();
	});

	it('allows a single-year band', () => {
		expect(eraRange(1942, 20, 20)).toEqual([1962, 1962]);
	});

	it('refuses a band whose upper age is past the plausible ceiling', () => {
		// eraRange delegates to yearWhenAge for both bounds, so an implausible upper age must
		// propagate as null rather than silently clamping to some in-range year.
		expect(eraRange(1942, 14, MAX_PLAUSIBLE_AGE + 1)).toBeNull();
	});

	it('accepts a band whose upper age sits exactly at the plausible ceiling', () => {
		expect(eraRange(1942, 0, MAX_PLAUSIBLE_AGE)).toEqual([1942, 1942 + MAX_PLAUSIBLE_AGE]);
	});
});

describe('formatEra', () => {
	it('formatEra uses an en dash', () => {
		expect(formatEra([1956, 1962])).toBe('1956–1962');
		expect(ERA_DASH).toBe('–');
		expect(formatEra([1956, 1962])).not.toContain('-');
	});

	it('collapses a single-year band to one number', () => {
		expect(formatEra([1962, 1962])).toBe('1962');
	});
});

describe('isPlausibleBirthYear', () => {
	it('rejects null, a typo, and a year off the end of the scale', () => {
		expect(isPlausibleBirthYear(null)).toBe(false);
		expect(isPlausibleBirthYear(19)).toBe(false);
		expect(isPlausibleBirthYear(1799)).toBe(false);
		expect(isPlausibleBirthYear(3001)).toBe(false);
	});

	it('accepts both ends of the band', () => {
		expect(isPlausibleBirthYear(1800)).toBe(true);
		expect(isPlausibleBirthYear(3000)).toBe(true);
	});
});
