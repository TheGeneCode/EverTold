import { describe, expect, it } from 'vitest';
import {
	exportFirstJournalId,
	isRemoved,
	livePeople,
	removalBlockedReason,
	removalPermanentlyBlocked,
	removalWarnings,
	removedPeople
} from './removal';
import { strings } from '#lib/strings.ts';
import type { AdminPerson, RemovalImpact } from '#lib/api/admin.ts';

function makeImpact(overrides: Partial<RemovalImpact> = {}): RemovalImpact {
	return {
		person_id: 'p-1',
		display_name: 'Ruth',
		writes_journal_id: null,
		writes_journal_title: null,
		entry_count: 0,
		reader_count: 0,
		reads_count: 0,
		device_count: 0,
		blocked: null,
		...overrides
	};
}

function makePerson(overrides: Partial<AdminPerson> = {}): AdminPerson {
	return {
		id: 'p-1',
		display_name: 'Ruth',
		is_steward: false,
		email: null,
		roles: ['journaler'],
		role: 'journaler',
		journal_id: 'journal-1',
		device_count: 0,
		latest_link_state: null,
		nudge: true,
		digest: true,
		answered: true,
		asked: true,
		journals: [],
		default_surface: null,
		removed_at: null,
		...overrides
	};
}

describe('removalWarnings', () => {
	it('names the journal, its entry count and its readers', () => {
		const impact = makeImpact({
			writes_journal_id: 'journal-1',
			writes_journal_title: "Mary's journal",
			entry_count: 12,
			reader_count: 3
		});

		const warnings = removalWarnings(impact);

		expect(warnings).toHaveLength(3);
		expect(warnings[0]).toContain("Mary's journal");
		expect(warnings.join(' ')).toContain('12');
		expect(warnings.join(' ')).toContain('3');
	});

	it('says nothing was written when the journal is empty', () => {
		const impact = makeImpact({
			writes_journal_id: 'journal-1',
			writes_journal_title: "Mary's journal",
			entry_count: 0
		});

		const warnings = removalWarnings(impact);

		expect(warnings).toContain(strings.admin.removeWritesNoEntries('Ruth'));
		expect(warnings).not.toContain(strings.admin.removeWritesEntries(0, 'Ruth'));
	});

	it('omits the reader line when nobody reads it', () => {
		const impact = makeImpact({
			writes_journal_id: 'journal-1',
			writes_journal_title: "Mary's journal",
			entry_count: 1,
			reader_count: 0
		});

		const warnings = removalWarnings(impact);

		expect(warnings.some((line) => line.includes('reads this journal'))).toBe(false);
	});

	it('is short for a viewer-only person', () => {
		const impact = makeImpact({
			writes_journal_id: null,
			reads_count: 2,
			device_count: 1
		});

		const warnings = removalWarnings(impact);

		expect(warnings).toHaveLength(2);
		expect(warnings.some((line) => line.includes('writes'))).toBe(false);
	});

	it('singularises one memory, one reader, one device', () => {
		const impact = makeImpact({
			writes_journal_id: 'journal-1',
			writes_journal_title: "Mary's journal",
			entry_count: 1,
			reader_count: 1,
			reads_count: 0,
			device_count: 1
		});

		const warnings = removalWarnings(impact);
		const joined = warnings.join(' ');

		expect(joined).not.toContain('1 memories');
		expect(joined).not.toContain('1 people');
		expect(joined).not.toContain('1 devices');
	});

	it('is empty on null impact', () => {
		expect(removalWarnings(null)).toEqual([]);
	});
});

describe('exportFirstJournalId', () => {
	it('offers the journal only when there are memories', () => {
		const withEntries = makeImpact({ writes_journal_id: 'journal-1', entry_count: 3 });
		const noEntries = makeImpact({ writes_journal_id: 'journal-1', entry_count: 0 });
		const noJournal = makeImpact({ writes_journal_id: null, entry_count: 3 });

		expect(exportFirstJournalId(withEntries)).toBe('journal-1');
		expect(exportFirstJournalId(noEntries)).toBeNull();
		expect(exportFirstJournalId(noJournal)).toBeNull();
	});
});

describe('removalBlockedReason', () => {
	it('maps self and last_steward, and passes through null', () => {
		expect(removalBlockedReason(makeImpact({ blocked: 'self' }))).toBe(
			strings.admin.removeBlockedSelf
		);
		expect(removalBlockedReason(makeImpact({ blocked: 'last_steward' }))).toBe(
			strings.admin.removeBlockedLastSteward
		);
		expect(removalBlockedReason(makeImpact({ blocked: null }))).toBeNull();
		expect(removalBlockedReason(null)).toBeNull();
	});
});

describe('removalPermanentlyBlocked', () => {
	it('is true only for a self block — last_steward can still lift', () => {
		expect(removalPermanentlyBlocked(makeImpact({ blocked: 'self' }))).toBe(true);
		expect(removalPermanentlyBlocked(makeImpact({ blocked: 'last_steward' }))).toBe(false);
		expect(removalPermanentlyBlocked(makeImpact({ blocked: null }))).toBe(false);
		expect(removalPermanentlyBlocked(null)).toBe(false);
	});
});

describe('isRemoved / livePeople / removedPeople', () => {
	it('partitions the list with no person in both halves', () => {
		const people = [
			makePerson({ id: 'a', removed_at: null }),
			makePerson({ id: 'b', removed_at: '2026-01-01T00:00:00Z' }),
			makePerson({ id: 'c', removed_at: null })
		];

		const live = livePeople(people);
		const removed = removedPeople(people);

		expect(live.map((p) => p.id)).toEqual(['a', 'c']);
		expect(removed.map((p) => p.id)).toEqual(['b']);
		expect(isRemoved(people[1])).toBe(true);
		expect(isRemoved(people[0])).toBe(false);
	});
});
