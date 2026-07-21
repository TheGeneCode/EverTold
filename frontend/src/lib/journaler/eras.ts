/**
 * The "a time in my life" shortcuts on the memory date picker.
 *
 * With a birth year these are real life stages with real year ranges, which is what makes
 * "Childhood" a usable answer for someone who cannot recall a date. Without one — the state
 * this phase always runs in, since the life-facts API arrives in phase 7 — they degrade to
 * plain decades, which are still far easier to answer than a calendar.
 *
 * `era` entries store their label in `Entry.era_label` and their span in
 * `occurred_start`/`occurred_end`, so an era is searchable and sortable like any other date.
 */
export interface EraShortcut {
	/** Shown on the button and stored in `era_label`. */
	label: string;
	startYear: number;
	endYear: number;
}

/** Life stages, in years since birth, inclusive of start and exclusive of end. */
const LIFE_STAGES: ReadonlyArray<{ label: string; fromAge: number; toAge: number }> = [
	{ label: 'Childhood', fromAge: 0, toAge: 13 },
	{ label: 'Teens', fromAge: 13, toAge: 20 },
	{ label: 'Young adult', fromAge: 20, toAge: 30 },
	{ label: 'Married years', fromAge: 30, toAge: 50 },
	{ label: 'Later years', fromAge: 50, toAge: 70 }
];

const DECADES_BACK = 8;

/**
 * `now` is injected so tests are not hostage to the system clock.
 *
 * Stages are clipped to the current year: a 25-year-old must not be offered "Married years
 * (1995–2015)" ending in the future, and a stage entirely in the future is dropped.
 */
export function eraShortcuts(birthYear: number | null, now: Date): EraShortcut[] {
	const thisYear = now.getFullYear();

	if (birthYear === null || !Number.isInteger(birthYear) || birthYear > thisYear) {
		// Plain decades, newest first, starting from the decade we are currently in.
		const currentDecade = Math.floor(thisYear / 10) * 10;
		return Array.from({ length: DECADES_BACK }, (_unused, index) => {
			const start = currentDecade - index * 10;
			return { label: `The ${start}s`, startYear: start, endYear: start + 9 };
		});
	}

	return LIFE_STAGES.flatMap((stage) => {
		const startYear = birthYear + stage.fromAge;
		if (startYear > thisYear) return [];
		const endYear = Math.min(birthYear + stage.toAge - 1, thisYear);
		return [{ label: `${stage.label} (${startYear}–${endYear})`, startYear, endYear }];
	});
}
