import type { MemoryDate } from '#lib/journaler/fields.ts';

/**
 * A photo taken this recently is far more likely to be a phone snap of an old print, or a fresh
 * scan, than the moment the memory is about. Its EXIF date is "today", so suggesting it would be
 * wrong more often than right.
 */
export const RECENT_DAYS = 60;

const DAY_MS = 86_400_000;

/**
 * The memory date a photo suggests, or null. Only ever a suggestion: the editor asks first.
 * Null when there is no taken date, when the memory is already dated (never second-guess the
 * Journaler), when the date is in the future (a wrong camera clock), before 1900, or within
 * RECENT_DAYS of `now`.
 */
export function suggestMemoryDate(
	taken: string | null,
	current: MemoryDate,
	now: Date
): MemoryDate | null {
	if (!taken || current.occurred_precision !== 'unknown') return null;
	const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(taken);
	if (!m) return null;
	const y = Number(m[1]);
	if (y < 1900) return null;
	const takenDay = Date.UTC(y, Number(m[2]) - 1, Number(m[3]));
	const today = Date.UTC(now.getFullYear(), now.getMonth(), now.getDate());
	const age = Math.round((today - takenDay) / DAY_MS);
	if (age < 0 || age < RECENT_DAYS) return null;
	return {
		occurred_precision: 'exact',
		occurred_start: taken,
		occurred_end: null,
		era_label: null
	};
}
