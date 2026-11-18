import type { OccurredPrecision } from '#lib/api/entries.ts';

/**
 * The four columns the memory date picker owns, named exactly as the API names them so a value
 * can be handed straight to `patchEntry` without a translation layer that could mislabel a
 * column. `MemoryDatePicker` emits this; `EntryEditor` merges it into `EntryFields`.
 */
export interface MemoryDate {
	occurred_precision: OccurredPrecision;
	occurred_start: string | null;
	occurred_end: string | null;
	era_label: string | null;
}

/** Everything the editor autosaves in one shot. */
export interface EntryFields extends MemoryDate {
	title: string | null;
	body: string;
}

/** A memory with no date at all — also the state every mode switch away from a date lands in. */
export const UNDATED: MemoryDate = {
	occurred_precision: 'unknown',
	occurred_start: null,
	occurred_end: null,
	era_label: null
};

/**
 * A whole year is stored as its full span, not as a bare year string: `occurred_start` is a
 * date column and phase 9's search and the timeline sort both compare it directly.
 */
export function yearStart(year: number): string {
	return `${String(year).padStart(4, '0')}-01-01`;
}

export function yearEnd(year: number): string {
	return `${String(year).padStart(4, '0')}-12-31`;
}

/**
 * Returns the year only when the text is unambiguously a 4-digit one. A half-typed "19" must
 * not be read as the year 19 and silently saved — the picker simply does not emit until this
 * returns a number.
 */
export function parseYear(text: string): number | null {
	if (!/^\d{4}$/.test(text.trim())) return null;
	const year = Number(text.trim());
	return Number.isInteger(year) ? year : null;
}
