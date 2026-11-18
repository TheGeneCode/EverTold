import { describe, expect, it } from 'vitest';
import { readJournals, writtenJournalId } from '#lib/admin/people.ts';
import { journal, person } from './helpers';

describe('writtenJournalId', () => {
	it('returns the written journal', () => {
		const both = person({
			journals: [journal({ relation: 'writes' }), journal({ journal_id: 'j2', relation: 'reads' })]
		});

		expect(writtenJournalId(both)).toBe('j1');
	});

	it('returns null for a pure Viewer', () => {
		const viewer = person({ journals: [journal({ relation: 'reads' })] });

		expect(writtenJournalId(viewer)).toBeNull();
	});

	it('returns null for a null person', () => {
		expect(writtenJournalId(null)).toBeNull();
	});

	it('returns null when `journals` is missing entirely, not just empty', () => {
		// Mirrors the `roles`-missing case in `roles.test.ts`: `person?.journals?.find` must tolerate a row
		// that predates this phase (or a hand-built fixture) with no `journals` key at all.
		const stale = person({ journals: [] });
		delete (stale as { journals?: unknown }).journals;

		expect(writtenJournalId(stale)).toBeNull();
	});

	it('returns the first writes entry when two are present, rather than throwing on the ambiguity', () => {
		// The domain should never produce two "writes" entries for one person, but `.find` picks
		// array order silently rather than flagging the conflict — documents that behaviour.
		const doubled = person({
			journals: [
				journal({ journal_id: 'first-writes', relation: 'writes' }),
				journal({ journal_id: 'second-writes', relation: 'writes' })
			]
		});

		expect(writtenJournalId(doubled)).toBe('first-writes');
	});
});

describe('readJournals', () => {
	it('excludes the written one', () => {
		const both = person({
			journals: [
				journal({ relation: 'writes' }),
				journal({ journal_id: 'j2', journaler_display_name: 'Sibling', relation: 'reads' })
			]
		});

		expect(readJournals(both)).toEqual([
			journal({ journal_id: 'j2', journaler_display_name: 'Sibling', relation: 'reads' })
		]);
	});

	it('returns an empty list for a null person', () => {
		expect(readJournals(null)).toEqual([]);
	});

	it('returns an empty list when `journals` is missing entirely, not just empty', () => {
		const stale = person({ journals: [] });
		delete (stale as { journals?: unknown }).journals;

		expect(readJournals(stale)).toEqual([]);
	});

	it('keeps every reads entry, including duplicate journal_ids, without de-duplicating', () => {
		// Two grants pointing at the same journal shouldn't occur, but `readJournals` is a plain
		// `.filter` with no de-dupe step — documents that both survive rather than one being
		// silently dropped.
		const duplicateReads = person({
			journals: [
				journal({ journal_id: 'j2', journaler_display_name: 'Sibling', relation: 'reads' }),
				journal({ journal_id: 'j2', journaler_display_name: 'Sibling', relation: 'reads' })
			]
		});

		expect(readJournals(duplicateReads)).toHaveLength(2);
	});

	it('drops a retired entry and keeps a live one from the same person', () => {
		const viewer = person({
			journals: [
				journal({ journal_id: 'j2', journaler_display_name: 'Sibling', relation: 'reads' }),
				journal({
					journal_id: 'j3',
					journaler_display_name: 'Gone',
					relation: 'reads',
					retired: true
				})
			]
		});

		expect(readJournals(viewer)).toEqual([
			journal({ journal_id: 'j2', journaler_display_name: 'Sibling', relation: 'reads' })
		]);
	});

	it('leaves a retired writes entry out of scope', () => {
		const journaler = person({ journals: [journal({ relation: 'writes', retired: true })] });

		expect(readJournals(journaler)).toEqual([]);
	});

	it('drops both when a duplicated reads entry is retired on every copy', () => {
		// Combines the two pre-existing "documents current behaviour" cases above: the retired
		// filter is a plain `&&` on the same `.filter` that already doesn't de-dupe, so it must
		// compose the same way for every copy, not just the first.
		const bothRetired = person({
			journals: [
				journal({
					journal_id: 'j2',
					journaler_display_name: 'Sibling',
					relation: 'reads',
					retired: true
				}),
				journal({
					journal_id: 'j2',
					journaler_display_name: 'Sibling',
					relation: 'reads',
					retired: true
				})
			]
		});

		expect(readJournals(bothRetired)).toEqual([]);
	});

	it('keeps only the live copy when a duplicated reads entry has one retired and one live version', () => {
		const mixedDuplicate = person({
			journals: [
				journal({
					journal_id: 'j2',
					journaler_display_name: 'Sibling',
					relation: 'reads',
					retired: true
				}),
				journal({
					journal_id: 'j2',
					journaler_display_name: 'Sibling',
					relation: 'reads',
					retired: false
				})
			]
		});

		expect(readJournals(mixedDuplicate)).toEqual([
			journal({
				journal_id: 'j2',
				journaler_display_name: 'Sibling',
				relation: 'reads',
				retired: false
			})
		]);
	});
});
