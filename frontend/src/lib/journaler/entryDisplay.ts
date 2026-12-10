import type { Entry } from '#lib/api/entries.ts';
import { strings } from '#lib/strings.ts';

/**
 * Pure display logic for entry cards and the save confirmation. As with
 * `admin/audiences.ts`, these functions choose which copy applies; they never author it.
 */

export type EntryBadge = { label: string; testId: string } | null;

/**
 * The one badge an entry card shows, or none.
 *
 * Draft outranks visibility on purpose: "not saved yet" is the more urgent thing for the
 * writer to know, and an unpublished entry's audience has not taken effect anyway. A
 * published entry on the standing audience gets **no** badge — that is the ordinary case,
 * and badging it would make the normal state look like an exception.
 */
export function entryBadge(entry: Entry): EntryBadge {
	if (entry.status === 'draft') return { label: strings.journal.badgeDraft, testId: 'badge-draft' };
	if (entry.visibility === 'private')
		return { label: strings.journal.badgePrivate, testId: 'badge-private' };
	if (entry.visibility === 'custom')
		return { label: strings.journal.badgeCustom, testId: 'badge-custom' };
	return null;
}

/**
 * The card's heading. An untitled entry is normal — the title is optional.
 *
 * Typed to the fields it reads rather than to `Entry` so a `SearchHit` — the same memory seen
 * through the search API's narrower shape — satisfies it directly. An adapter would be a second
 * place for "what an untitled story is called" to drift.
 */
export function entryHeading(entry: Pick<Entry, 'title'>): string {
	const title = entry.title?.trim();
	return title && title.length > 0 ? title : strings.journal.untitled;
}

/** A one-line preview of the body, collapsed to a single line and cut on a word boundary. */
export function entryPreview(entry: Entry, maxLength = 120): string {
	const collapsed = entry.body.replace(/\s+/g, ' ').trim();
	if (collapsed.length <= maxLength) return collapsed;
	const cut = collapsed.slice(0, maxLength);
	const lastSpace = cut.lastIndexOf(' ');
	return `${(lastSpace > 0 ? cut.slice(0, lastSpace) : cut).trimEnd()}…`;
}

/**
 * A calendar date (`YYYY-MM-DD`, as the API sends `occurred_start`) in the reader's locale.
 *
 * `new Date('1998-06-20')` is UTC midnight, so formatting it in local time shows 19 June
 * anywhere west of Greenwich. Formatting in UTC keeps the day the writer chose. Every display
 * of a memory date goes through here so none of them can drift a day.
 */
export function calendarDateLabel(
	isoDate: string,
	options: Intl.DateTimeFormatOptions = {}
): string {
	return new Date(isoDate).toLocaleDateString(undefined, { ...options, timeZone: 'UTC' });
}

/**
 * When the memory happened, in the fuzzy-friendly words the writer chose — "around 1972",
 * "in her childhood", "sometime in 1955–1961".
 *
 * Lives here rather than in either read page because both the Journaler's and the Viewer's
 * reading views show it, and a memory date that reads one way to the writer and another way
 * to their family would be its own small betrayal of §13's truth-telling rule.
 *
 * Typed to the four date fields for the same reason `entryHeading` is: a search hit carries
 * them and nothing else, and must date a memory identically to the reading view.
 */
export function memoryDateSummary(
	entry: Pick<Entry, 'occurred_precision' | 'occurred_start' | 'occurred_end' | 'era_label'>
): string {
	const { occurred_precision, occurred_start, occurred_end, era_label } = entry;
	if (occurred_precision === 'era' && era_label) return strings.memoryDate.summaryEra(era_label);
	if (occurred_precision === 'exact' && occurred_start)
		return strings.memoryDate.summaryExact(calendarDateLabel(occurred_start));
	if (occurred_precision === 'year' && occurred_start)
		return strings.memoryDate.summaryYear(new Date(occurred_start).getUTCFullYear());
	if (occurred_precision === 'range' && occurred_start && occurred_end)
		return strings.memoryDate.summaryRange(
			new Date(occurred_start).getUTCFullYear(),
			new Date(occurred_end).getUTCFullYear()
		);
	return strings.memoryDate.summaryUnknown;
}

/** The confirmation copy for whatever visibility the entry was saved with. */
export function confirmationFor(entry: Entry, audienceName: string | null): string {
	if (entry.visibility === 'private') return strings.publish.confirmPrivate;
	if (entry.visibility === 'custom')
		return strings.publish.confirmCustom(audienceName ?? strings.publish.chooseWhoCustom);
	return strings.publish.confirmShared;
}
