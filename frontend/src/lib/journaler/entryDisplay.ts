import type { Entry } from '$lib/api/entries';
import { strings } from '$lib/strings';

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

/** The card's heading. An untitled entry is normal — the title is optional. */
export function entryHeading(entry: Entry): string {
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

/** The confirmation copy for whatever visibility the entry was saved with. */
export function confirmationFor(entry: Entry, audienceName: string | null): string {
	if (entry.visibility === 'private') return strings.publish.confirmPrivate;
	if (entry.visibility === 'custom')
		return strings.publish.confirmCustom(audienceName ?? strings.publish.chooseWhoCustom);
	return strings.publish.confirmShared;
}
