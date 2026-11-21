import { describe, expect, it } from 'vitest';
import type { MirrorEntry, MirrorJournal } from '#lib/sync/db.ts';
import { strings } from '#lib/strings.ts';
import {
	feedItems,
	type FeedItem,
	highestRev,
	newCount,
	relativeDay,
	seenWatermark
} from '#lib/viewer/feed.ts';

/**
 * Local fixtures rather than `#lib/sync/test-helpers`: this spec runs in the `server` Vitest
 * project, which has no IndexedDB, and the helpers pull in the Dexie singleton.
 */

const VIEWER = 'viewer-person';

function entry(overrides: Partial<MirrorEntry> = {}): MirrorEntry {
	return {
		id: 'entry-1',
		journal_id: 'mary-journal',
		title: null,
		body: 'A memory.',
		status: 'published',
		visibility: 'standing',
		occurred_precision: 'unknown',
		occurred_start: null,
		occurred_end: null,
		era_label: null,
		answered_prompt_id: null,
		answered_prompt_text: null,
		conflict_of_entry_id: null,
		attachments: [],
		created_at: '2026-07-21T10:00:00Z',
		updated_at: '2026-07-21T10:00:00Z',
		deleted_at: null,
		rev: 1,
		is_deleted: 0,
		is_conflict: 0,
		...overrides
	};
}

function journal(overrides: Partial<MirrorJournal> = {}): MirrorJournal {
	return {
		id: 'mary-journal',
		journaler_person_id: 'mary',
		journaler_display_name: 'Mary',
		title: "Mary's journal",
		default_audience_id: null,
		cadence: 'off',
		cadence_n: null,
		timezone: 'Europe/London',
		created_at: '2026-01-01T00:00:00Z',
		...overrides
	};
}

const emptyItem: FeedItem = {
	entryId: 'e',
	journalId: 'j',
	headline: 'x',
	preview: 'x',
	when: 'Today',
	isNew: false,
	rev: 1
};

const MARY = journal();
const MINE = journal({
	id: 'my-journal',
	journaler_person_id: VIEWER,
	journaler_display_name: 'Me'
});

describe('feedItems', () => {
	it("excludes the viewer's own journal", () => {
		// A feed line telling somebody what they wrote last Tuesday is noise; the feed is for
		// hearing *from* family.
		const items = feedItems(
			[entry({ id: 'hers' }), entry({ id: 'mine', journal_id: 'my-journal' })],
			[MARY, MINE],
			VIEWER,
			0
		);

		expect(items.map((item) => item.entryId)).toEqual(['hers']);
	});

	it('sorts newest written first with an id tiebreak', () => {
		const tied = '2026-05-01T00:00:00.000Z';
		const items = feedItems(
			[
				entry({ id: 'aaa', created_at: tied }),
				entry({ id: 'zzz', created_at: tied }),
				entry({ id: 'older', created_at: '2026-04-01T00:00:00.000Z' })
			],
			[MARY],
			VIEWER,
			0
		);

		expect(items.map((item) => item.entryId)).toEqual(['zzz', 'aaa', 'older']);
	});

	it('marks unseen entries new', () => {
		const items = feedItems(
			[
				entry({ id: 'seen', rev: 4 }),
				entry({ id: 'watermark', rev: 5 }),
				entry({ id: 'unseen', rev: 6 })
			],
			[MARY],
			VIEWER,
			5
		);

		expect(items.filter((item) => item.isNew).map((item) => item.entryId)).toEqual(['unseen']);
		expect(newCount(items)).toBe(1);
	});

	it('marks everything new on a device that has read nothing', () => {
		const items = feedItems([entry({ rev: 1 })], [MARY], VIEWER, 0);

		expect(newCount(items)).toBe(1);
	});

	it('drops entries whose journal is not cached', () => {
		// Rendering "somebody wrote about her wedding" tells a reader nothing, and the boot path
		// refreshes the cache anyway.
		const items = feedItems([entry({ journal_id: 'unknown-journal' })], [MARY], VIEWER, 0);

		expect(items).toEqual([]);
	});

	it('excludes drafts and soft-deleted rows', () => {
		// Belt-and-braces: the server's `visible_entry_filter` should never send either to a
		// Viewer, but a person who both writes and reads mirrors their own drafts.
		const items = feedItems(
			[
				entry({ id: 'draft', status: 'draft' }),
				entry({ id: 'trashed', is_deleted: 1, deleted_at: '2026-07-22T00:00:00Z' }),
				entry({ id: 'live' })
			],
			[MARY],
			VIEWER,
			0
		);

		expect(items.map((item) => item.entryId)).toEqual(['live']);
	});

	it('headline names the journaler', () => {
		const [item] = feedItems([entry({ title: 'The wedding' })], [MARY], VIEWER, 0);

		expect(item.headline).toBe(strings.viewer.feedHeadline('Mary', 'The wedding'));
		expect(item.headline).toContain('Mary');
		expect(item.headline).toContain('The wedding');
	});

	it('untitled entry still reads as a sentence', () => {
		const [item] = feedItems([entry({ title: null })], [MARY], VIEWER, 0);

		expect(item.headline).toBe(strings.viewer.feedHeadline('Mary', strings.journal.untitled));
	});

	it('carries the rev, so the watermark can be drawn from what was shown', () => {
		// The own-journal entry sits at a higher rev than anything the feed renders. Taking the
		// watermark from `feedItems` rather than from the mirror is what stops it marking a
		// sibling's unread memory as seen.
		const items = feedItems(
			[entry({ id: 'hers', rev: 3 }), entry({ id: 'mine', journal_id: 'my-journal', rev: 10 })],
			[MARY, MINE],
			VIEWER,
			0
		);

		expect(highestRev(items)).toBe(3);
	});

	it('carries the journal id so a card can link onward', () => {
		const [item] = feedItems([entry()], [MARY], VIEWER, 0);

		expect(item.journalId).toBe('mary-journal');
	});

	it('previews the body rather than reprinting it', () => {
		const [item] = feedItems([entry({ body: 'x'.repeat(400) })], [MARY], VIEWER, 0);

		expect(item.preview.endsWith('…')).toBe(true);
		expect(item.preview.length).toBeLessThanOrEqual(141);
	});

	it('is empty for an empty mirror', () => {
		expect(feedItems([], [MARY], VIEWER, 0)).toEqual([]);
	});
});

describe('highestRev', () => {
	it('is zero for an empty mirror, so an empty feed marks nothing seen', () => {
		expect(highestRev([])).toBe(0);
	});

	it('is the largest rev present, not the last one', () => {
		expect(highestRev([entry({ rev: 9 }), entry({ rev: 3 })])).toBe(9);
	});
});

describe('newCount', () => {
	it('is zero when nothing in the list is new', () => {
		expect(newCount([{ ...emptyItem, isNew: false }])).toBe(0);
	});

	it('is zero for an empty list', () => {
		expect(newCount([])).toBe(0);
	});
});

describe('seenWatermark', () => {
	const item = (entryId: string, rev: number): { entryId: string; rev: number } => ({
		entryId,
		rev
	});

	it.each([
		{ name: 'nothing shown and nothing unseen', shown: [], unseen: [], expected: 0 },
		{
			name: 'every unseen item is on screen: highest shown rev',
			shown: [item('a', 9), item('b', 3)],
			unseen: [item('a', 9)],
			expected: 9
		},
		{
			name: 'no unseen items: highest shown rev',
			shown: [item('a', 4)],
			unseen: [],
			expected: 4
		},
		{
			name: 'an unshown unseen item below the shown max caps at its rev - 1',
			shown: [item('a', 10)],
			unseen: [item('a', 10), item('hidden', 3)],
			expected: 2
		},
		{
			name: 'an unshown unseen item above the shown max does not lower the mark below it',
			shown: [item('a', 5)],
			unseen: [item('hidden', 8)],
			expected: 5
		},
		{
			name: 'the lowest of several unshown items wins',
			shown: [item('a', 20)],
			unseen: [item('h1', 12), item('h2', 7)],
			expected: 6
		},
		{
			name: 'nothing shown but something unseen stays unmarked',
			shown: [],
			unseen: [item('hidden', 4)],
			expected: 0
		}
	])('$name', ({ shown, unseen, expected }) => {
		expect(seenWatermark(shown, unseen)).toBe(expected);
	});
});

describe('relativeDay', () => {
	// Local noon, so no test is one timezone away from landing on a different calendar day.
	const now = new Date(2026, 6, 15, 12, 0, 0);
	const iso = (date: Date): string => date.toISOString();
	const format = (date: Date, options: Intl.DateTimeFormatOptions): string =>
		new Intl.DateTimeFormat(undefined, options).format(date);

	it('calls one minute past midnight today "Today"', () => {
		expect(relativeDay(iso(new Date(2026, 6, 15, 0, 1)), now)).toBe(strings.viewer.whenToday);
	});

	it('calls one minute before midnight "Yesterday", not "Today"', () => {
		// Calendar days, not elapsed milliseconds: 23:59 yesterday is 12 hours ago.
		expect(relativeDay(iso(new Date(2026, 6, 14, 23, 59)), now)).toBe(strings.viewer.whenYesterday);
	});

	it('names the weekday six days back', () => {
		const written = new Date(2026, 6, 9, 9, 0);
		expect(relativeDay(iso(written), now)).toBe(format(written, { weekday: 'long' }));
	});

	it('switches to a date eight days back', () => {
		const written = new Date(2026, 6, 7, 9, 0);
		expect(relativeDay(iso(written), now)).toBe(format(written, { day: 'numeric', month: 'long' }));
	});

	it('switches to a date at exactly seven days, where a weekday name would be ambiguous', () => {
		const written = new Date(2026, 6, 8, 9, 0);
		expect(relativeDay(iso(written), now)).toBe(format(written, { day: 'numeric', month: 'long' }));
	});

	it('adds the year once the memory is from a previous one', () => {
		const written = new Date(2023, 2, 12, 9, 0);
		expect(relativeDay(iso(written), now)).toBe(
			format(written, { day: 'numeric', month: 'long', year: 'numeric' })
		);
	});

	it('treats a future timestamp as today rather than announcing tomorrow', () => {
		// A clock disagreed; a memory does not arrive tomorrow.
		expect(relativeDay(iso(new Date(2026, 6, 20, 9, 0)), now)).toBe(strings.viewer.whenToday);
	});

	it('says nothing at all about an unparseable timestamp', () => {
		expect(relativeDay('not-a-date', now)).toBe('');
	});

	it('says nothing about an empty string either', () => {
		expect(relativeDay('', now)).toBe('');
	});

	it('survives a 23-hour clock-forward day without shifting the label by one', () => {
		// UK clocks sprang forward at 01:00 on 2026-03-29 — that calendar day was 23 hours long.
		// Rounding the day difference (rather than flooring elapsed milliseconds) is what keeps
		// "Yesterday" correct across it instead of reading as "two days ago".
		const dstNow = new Date(2026, 2, 30, 9, 0);
		const written = new Date(2026, 2, 29, 8, 0);
		expect(relativeDay(iso(written), dstNow)).toBe(strings.viewer.whenYesterday);
	});

	it('treats an exact now-equals-written moment as "Today"', () => {
		expect(relativeDay(iso(now), now)).toBe(strings.viewer.whenToday);
	});
});
