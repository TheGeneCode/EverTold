/**
 * Year arithmetic for prompt personalization. No clock, no network, no storage.
 *
 * **Counterpart: `backend/src/evertold/prompts/agemath.py`.** This is a literal translation —
 * same names, same argument order, same return shapes — so a reader can diff the two files.
 * `shared/template-cases.json` is what keeps them honest: both stacks execute it
 * (`template.conformance.test.ts` here, `backend/tests/test_template_conformance.py` there).
 *
 * Life facts store **years only** (docs/ARCHITECTURE.md §Data model), so every function here is
 * year-granular by design rather than by omission. `ageIn(1942, 1972)` is 30 — "the age you
 * reach during that year" — which is one year high before the birthday. That imprecision is
 * deliberate and visible: the copy says "You were 30 that year", which nobody hears as a claim
 * about a specific day.
 *
 * `null`, never `undefined`, for the "no answer" case: it matches the wire shape
 * (`birth_year: number | null`) and stops an accidental `undefined` slipping through a `??`.
 */

// En dash, not a hyphen: this is a range in prose read aloud by screen readers
// (UX-PRINCIPLES §11), not a minus sign.
export const ERA_DASH = '–';

export const MIN_PLAUSIBLE_YEAR = 1800;
export const MAX_PLAUSIBLE_AGE = 130;

/** A calendar-year band, inclusive at both ends. Mirrors Python's `tuple[int, int]`. */
export type Era = readonly [number, number];

/**
 * The age reached during `year`, or null when `year` precedes the birth year.
 *
 * null rather than a negative number: "you were -4 that year" is not a sentence, and the
 * caller's job on null is to drop the enrichment clause, not to print anything.
 */
export function ageIn(birthYear: number, year: number): number | null {
	if (year < birthYear) return null;
	return year - birthYear;
}

/** The year they turned `age`, or null for a negative or implausible age. */
export function yearWhenAge(birthYear: number, age: number): number | null {
	if (age < 0 || age > MAX_PLAUSIBLE_AGE) return null;
	return birthYear + age;
}

/**
 * The calendar years spanned by an age band, or null when the band is unusable.
 *
 * Unusable means: either bound missing (an untagged reservoir prompt), a negative bound, or an
 * inverted band. Swapping an inverted band would invent a range nobody authored, so it is
 * refused instead.
 */
export function eraRange(
	birthYear: number,
	minAge: number | null,
	maxAge: number | null
): Era | null {
	if (minAge === null || maxAge === null) return null;
	if (minAge < 0 || maxAge < 0 || maxAge < minAge) return null;
	const start = yearWhenAge(birthYear, minAge);
	const end = yearWhenAge(birthYear, maxAge);
	if (start === null || end === null) return null;
	return [start, end];
}

/** An era band as prose: "1956–1962", or just "1956" when both bounds are one year. */
export function formatEra(era: Era): string {
	const [start, end] = era;
	return start === end ? String(start) : `${start}${ERA_DASH}${end}`;
}

/**
 * Whether a stored birth year can be reasoned about at all.
 *
 * Guards the guided form and the draw against a typo like `19` or `20422` producing a prompt
 * that says "you were 2006 that year". Deliberately generous at the top end (`3000`) — the
 * check exists to catch nonsense, not to police the future.
 */
export function isPlausibleBirthYear(year: number | null): boolean {
	return year !== null && MIN_PLAUSIBLE_YEAR <= year && year <= 3000;
}
