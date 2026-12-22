import { describe, expect, it } from 'vitest';
import { strings } from '#lib/strings.ts';
import { toMirrorEntry } from '#lib/sync/db.ts';
import { makeEntry, makeJournal } from '#lib/sync/test-helpers.ts';
import { alsoAskCandidates, otherTellings } from '#lib/tellings.ts';

const mirror = (overrides: Parameters<typeof makeEntry>[0]) =>
	toMirrorEntry(makeEntry({ telling_group_id: 'g', status: 'published', ...overrides }));

const journals = [
	makeJournal({ id: 'ja', journaler_person_id: 'pa', journaler_display_name: 'Ann' }),
	makeJournal({ id: 'jb', journaler_person_id: 'pb', journaler_display_name: 'Bob' }),
	makeJournal({ id: 'jme', journaler_person_id: 'me', journaler_display_name: 'Me' })
];

describe('otherTellings', () => {
	it('returns [] without a group', () => {
		const candidates = [mirror({ id: 'y', journal_id: 'ja' })];

		expect(otherTellings({ id: 'x', telling_group_id: null }, candidates, journals, 'me')).toEqual(
			[]
		);
		expect(otherTellings({ id: 'x' }, candidates, journals, 'me')).toEqual([]);
	});

	it('filters drafts, trash, conflicts, self, other groups and unknown journals', () => {
		const candidates = [
			mirror({ id: 'draft', journal_id: 'ja', status: 'draft' }),
			mirror({ id: 'trash', journal_id: 'ja', deleted_at: '2026-01-01T00:00:00Z' }),
			mirror({ id: 'conf', journal_id: 'ja', conflict_of_entry_id: 'orig' }),
			mirror({ id: 'x', journal_id: 'ja' }),
			mirror({ id: 'other', journal_id: 'ja', telling_group_id: 'h' }),
			mirror({ id: 'unknown', journal_id: 'nope' }),
			mirror({ id: 'ok', journal_id: 'ja', title: 'Summer' })
		];

		const result = otherTellings({ id: 'x', telling_group_id: 'g' }, candidates, journals, 'me');

		expect(result).toEqual([
			{ entryId: 'ok', journalerName: 'Ann', own: false, heading: 'Summer' }
		]);
	});

	it('marks own and sorts by name', () => {
		const candidates = [
			mirror({ id: 'b', journal_id: 'jb' }),
			mirror({ id: 'me', journal_id: 'jme' }),
			mirror({ id: 'a', journal_id: 'ja' })
		];

		const result = otherTellings({ id: 'x', telling_group_id: 'g' }, candidates, journals, 'me');

		expect(result.map((t) => [t.journalerName, t.own])).toEqual([
			['Ann', false],
			['Bob', false],
			['Me', true]
		]);
	});
});

describe('alsoAskCandidates', () => {
	it('drops own and the selected journal', () => {
		expect(alsoAskCandidates(journals, 'ja', 'me')).toEqual([{ journalId: 'jb', name: 'Bob' }]);
	});
});

describe('strings.tellings.joinNames', () => {
	it('joins without an Oxford comma', () => {
		expect(strings.tellings.joinNames(['A'])).toBe('A');
		expect(strings.tellings.joinNames(['A', 'B'])).toBe('A and B');
		expect(strings.tellings.joinNames(['A', 'B', 'C'])).toBe('A, B and C');
	});
});
