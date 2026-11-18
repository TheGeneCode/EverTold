import { describe, expect, it } from 'vitest';
import type { MirrorJournal } from '#lib/sync/db.ts';
import { pickSelectedJournal, readableJournals } from '#lib/viewer/selection.ts';

function journal(id: string, personId: string): MirrorJournal {
	return {
		id,
		journaler_person_id: personId,
		journaler_display_name: personId,
		title: `${personId}'s journal`,
		default_audience_id: null,
		cadence: 'off',
		cadence_n: null,
		timezone: 'Europe/London',
		created_at: '2026-01-01T00:00:00Z'
	};
}

const MARY = journal('j-mary', 'mary');
const ALAN = journal('j-alan', 'alan');
const MINE = journal('j-mine', 'me');

describe('readableJournals', () => {
	it('drops the journal this person writes', () => {
		expect(readableJournals([MARY, MINE], 'me')).toEqual([MARY]);
	});

	it('keeps every journal for a person who writes none', () => {
		expect(readableJournals([MARY, ALAN], 'me')).toEqual([MARY, ALAN]);
	});

	it('is empty when the only journal is their own', () => {
		expect(readableJournals([MINE], 'me')).toEqual([]);
	});
});

describe('pickSelectedJournal', () => {
	it('honours what was remembered', () => {
		expect(pickSelectedJournal([MARY, ALAN], 'j-alan')).toBe(ALAN);
	});

	it('falls back to the first journal when nothing was remembered', () => {
		expect(pickSelectedJournal([MARY, ALAN], null)).toBe(MARY);
	});

	it('falls back to the first journal when the remembered one is no longer reachable', () => {
		// A revoked grant, or a Steward's tidy-up. A reader who can still read somebody must
		// never find an empty tab.
		expect(pickSelectedJournal([MARY, ALAN], 'j-gone')).toBe(MARY);
	});

	it('is null when there is nothing to read', () => {
		expect(pickSelectedJournal([], 'j-mary')).toBeNull();
	});

	it('treats an empty-string id as remembered-nothing rather than matching a journal', () => {
		expect(pickSelectedJournal([MARY, ALAN], '')).toBe(MARY);
	});
});
