import type { MirrorEntry, MirrorJournal } from '#lib/sync/db.ts';
import { entryHeading, entryPreview } from '#lib/journaler/entryDisplay.ts';
import { strings } from '#lib/strings.ts';

export interface FeedItem {
	readonly entryId: string;
	readonly journalId: string;
	/** "Mary wrote about her wedding" — already a sentence, ready to render. */
	readonly headline: string;
	readonly preview: string;
	/** "Tuesday", "12 March" — a *written* date, not the memory's date. */
	readonly when: string;
	readonly isNew: boolean;
	/** Carried so the watermark can be drawn from what was *shown*, not from the whole mirror. */
	readonly rev: number;
}

/**
 * The family feed: everything this person can read, newest-written first, warm rather than
 * administrative.
 *
 * Journals this person writes themselves are excluded. Their own entries reach them through
 * My Journal, and a feed line telling somebody what they wrote last Tuesday is noise — the
 * feed is for hearing *from* family.
 *
 * Drafts and trash cannot appear: `pull` only ever mirrors what `visible_entry_filter` lets
 * through, and a Viewer's branch of that predicate excludes both. The status and soft-delete
 * checks below are belt-and-braces for a person who both writes and views; this function makes
 * no visibility decision of its own, deliberately — there is exactly one predicate and it
 * lives on the server.
 */
export function feedItems(
	entries: readonly MirrorEntry[],
	journals: readonly MirrorJournal[],
	viewerPersonId: string,
	seenRev: number,
	now: Date = new Date()
): FeedItem[] {
	const byId = new Map(journals.map((journal) => [journal.id, journal]));
	return entries
		.filter(feedFilter(journals, viewerPersonId))
		.sort((a, b) =>
			a.created_at === b.created_at
				? b.id.localeCompare(a.id)
				: b.created_at.localeCompare(a.created_at)
		)
		.map((entry) => {
			// Non-null: the filter above dropped every entry whose journal is missing.
			const journal = byId.get(entry.journal_id) as MirrorJournal;
			return {
				entryId: entry.id,
				journalId: entry.journal_id,
				headline: strings.viewer.feedHeadline(journal.journaler_display_name, entryHeading(entry)),
				preview: entryPreview(entry, 140),
				when: relativeDay(entry.created_at, now),
				isNew: entry.rev > seenRev,
				rev: entry.rev
			};
		});
}

/**
 * Whether one mirrored entry belongs on this person's feed — `feedItems`' rule, on its own so
 * the screen can hand it to the mirror's windowed read (`sync/mirror.ts::windowAllMirrorEntries`)
 * and a window counts only rows the feed will show.
 */
export function feedFilter(
	journals: readonly MirrorJournal[],
	viewerPersonId: string
): (entry: MirrorEntry) => boolean {
	const byId = new Map(journals.map((journal) => [journal.id, journal]));
	return (entry) => {
		const journal = byId.get(entry.journal_id);
		// An entry whose journal is not cached is dropped rather than rendered nameless:
		// "somebody wrote about her wedding" tells a Viewer nothing, and the boot path
		// refreshes the cache anyway.
		return (
			journal !== undefined &&
			journal.journaler_person_id !== viewerPersonId &&
			entry.is_deleted === 0 &&
			entry.status === 'published'
		);
	};
}

/**
 * The watermark to store once `shown` has been on screen, when the feed is a window.
 *
 * `unseen` is every feed item above the current watermark, loaded or not. `highestRev(shown)`
 * alone would be wrong: a memory below the window — a long-ago draft published today, or a
 * whole journal that arrives with a new grant — can carry a *lower* rev than something shown,
 * and the watermark would mark it seen while it was never on screen. So the mark stops just
 * short of the lowest-rev unseen item the window has not reached.
 *
 * Errs one way only: an item shown above that cap stays "new" one more visit, which is a
 * repeated chip, never a missed memory.
 */
export function seenWatermark(
	shown: readonly Pick<FeedItem, 'entryId' | 'rev'>[],
	unseen: readonly Pick<FeedItem, 'entryId' | 'rev'>[]
): number {
	const shownIds = new Set(shown.map((item) => item.entryId));
	const cap = unseen.reduce(
		(lowest, item) =>
			!shownIds.has(item.entryId) && item.rev - 1 < lowest ? item.rev - 1 : lowest,
		Number.POSITIVE_INFINITY
	);
	return Math.min(highestRev(shown), cap);
}

/** How many unseen items the badge shows. Counts the same set `feedItems` renders. */
export function newCount(items: readonly FeedItem[]): number {
	return items.filter((item) => item.isNew).length;
}

/**
 * The high-water mark to store once these items have been on screen. Zero for an empty feed,
 * which `markSeen` then ignores — an empty feed has told the reader nothing to remember.
 *
 * Take this over `feedItems`' output, never over the raw mirror: the mirror also holds entries
 * the feed deliberately never shows — the reader's own journal above all — and one of those
 * sitting at a higher `rev` would silently mark a sibling's unread memory as already seen.
 */
export function highestRev(items: readonly { rev: number }[]): number {
	return items.reduce((highest, item) => (item.rev > highest ? item.rev : highest), 0);
}

// Built once rather than per row: constructing an Intl formatter is the expensive part, and a
// feed of a hundred entries formats three ways at most.
const weekdayFormat = new Intl.DateTimeFormat(undefined, { weekday: 'long' });
const dayMonthFormat = new Intl.DateTimeFormat(undefined, { day: 'numeric', month: 'long' });
const dayMonthYearFormat = new Intl.DateTimeFormat(undefined, {
	day: 'numeric',
	month: 'long',
	year: 'numeric'
});

/** Midnight local time on the calendar day a moment falls in. */
function startOfDay(date: Date): number {
	return new Date(date.getFullYear(), date.getMonth(), date.getDate()).getTime();
}

/**
 * "Today" / "Yesterday" / "Tuesday" / "12 March" / "12 March 2023".
 *
 * Warm, not precise (§9). Anything inside the last week gets a weekday name because that is
 * how people actually talk about recent things; older than that gets a date, and older than
 * this year gets a year so "12 March" can never mean four years ago.
 *
 * Calendar days are compared, not elapsed milliseconds: 11pm yesterday to 1am today is
 * "Yesterday", not "Today". Rounding the day difference is what keeps a 23- or 25-hour
 * daylight-saving day from shifting every label by one.
 */
export function relativeDay(iso: string, now: Date = new Date()): string {
	const written = new Date(iso);
	// An unparseable timestamp must not render "Invalid Date" at an elder. Nothing sensible
	// can be said about when it was written, so nothing is.
	if (Number.isNaN(written.getTime())) return '';

	const days = Math.round((startOfDay(now) - startOfDay(written)) / 86_400_000);
	// A future timestamp means a clock disagreed, not that a memory arrives tomorrow.
	if (days <= 0) return strings.viewer.whenToday;
	if (days === 1) return strings.viewer.whenYesterday;
	if (days < 7) return weekdayFormat.format(written);
	if (written.getFullYear() === now.getFullYear()) return dayMonthFormat.format(written);
	return dayMonthYearFormat.format(written);
}
