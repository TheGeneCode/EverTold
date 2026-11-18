import { describe, expect, it } from 'vitest';
import {
	personRelationshipLines,
	personSummary,
	relationshipLabels,
	roleLabel
} from '#lib/admin/people.ts';
import { strings } from '#lib/strings.ts';
import { journal, person } from './helpers';

describe('relationshipLabels', () => {
	it('names the specific journal a Viewer reads, not a generic "the journal" (BACKLOG: main admin page)', () => {
		const viewer = person({
			role: 'viewer',
			roles: ['viewer'],
			journal_id: null,
			journals: [
				journal({ journal_id: 'j2', journaler_display_name: 'Sibling', relation: 'reads' })
			]
		});

		expect(relationshipLabels(viewer)).toEqual([strings.admin.readsJournal('Sibling')]);
	});

	it('names every journal a multi-journal Viewer reads, in journals-array order', () => {
		const viewer = person({
			role: 'viewer',
			roles: ['viewer'],
			journal_id: null,
			journals: [
				journal({ journal_id: 'j2', journaler_display_name: 'Sibling', relation: 'reads' }),
				journal({ journal_id: 'j3', journaler_display_name: 'Pops', relation: 'reads' })
			]
		});

		expect(relationshipLabels(viewer)).toEqual([
			strings.admin.readsJournal('Sibling'),
			strings.admin.readsJournal('Pops')
		]);
	});

	it('orders writes before reads before steward for someone holding all three', () => {
		const person3 = person({
			roles: ['journaler', 'viewer', 'steward'],
			is_steward: true,
			journals: [
				journal({ relation: 'writes' }),
				journal({ journal_id: 'j2', journaler_display_name: 'Sibling', relation: 'reads' })
			]
		});

		expect(relationshipLabels(person3)).toEqual([
			strings.admin.writesJournal,
			strings.admin.readsJournal('Sibling'),
			strings.admin.isSteward
		]);
	});

	it('is empty for a Viewer with no current grant', () => {
		const viewer = person({
			role: 'viewer',
			roles: ['viewer'],
			journal_id: null,
			journals: []
		});

		expect(relationshipLabels(viewer)).toEqual([]);
	});

	it('omits a retired read journal — the Viewer no longer has that access', () => {
		// `PersonJournalOut.retired` exists specifically so a screen can tell a live grant from
		// one whose journaler has since been removed (backend: `people/service.py::remove_person`
		// retires the journal but leaves the Grant and the `journals` entry in place). `readJournals`
		// excludes retired entries, matching the server-side rule already in
		// `api/admin/people.py::_person_grants`, so `relationshipLabels` never names access the Viewer
		// does not have.
		const viewer = person({
			role: 'viewer',
			roles: ['viewer'],
			journal_id: null,
			journals: [
				journal({
					journal_id: 'j2',
					journaler_display_name: 'Sibling',
					relation: 'reads',
					retired: true
				})
			]
		});

		expect(relationshipLabels(viewer)).toEqual([]);
	});

	it('still names a live read alongside a retired one', () => {
		const viewer = person({
			role: 'viewer',
			roles: ['viewer'],
			journal_id: null,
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

		expect(relationshipLabels(viewer)).toEqual([strings.admin.readsJournal('Sibling')]);
	});

	it('still names the journal a removed Journaler writes', () => {
		const journaler = person({
			roles: ['journaler'],
			journals: [journal({ relation: 'writes', retired: true })]
		});

		expect(relationshipLabels(journaler)).toEqual([strings.admin.writesJournal]);
	});

	it('names only what a Journaler-who-also-reads writes when their only read grant is retired', () => {
		// Handoff risk area 1: a person holding both `journaler` and `viewer` whose sole read
		// grant is retired must still get `writesJournal` from `relationshipLabels` — the
		// retired-read filter must not empty out an otherwise-non-empty list.
		const writerWhoOnceRead = person({
			roles: ['journaler', 'viewer'],
			journals: [
				journal({ relation: 'writes' }),
				journal({
					journal_id: 'j2',
					journaler_display_name: 'Sibling',
					relation: 'reads',
					retired: true
				})
			]
		});

		expect(relationshipLabels(writerWhoOnceRead)).toEqual([strings.admin.writesJournal]);
	});
});

describe('personRelationshipLines', () => {
	it('says the Viewer reads nothing when their only grant is retired', () => {
		const viewer = person({
			role: 'viewer',
			roles: ['viewer'],
			journal_id: null,
			journals: [
				journal({
					journal_id: 'j2',
					journaler_display_name: 'Sibling',
					relation: 'reads',
					retired: true
				})
			]
		});

		expect(personRelationshipLines(viewer)).toEqual([strings.admin.readsNothing]);
	});

	it('says the Viewer reads nothing when their grant was revoked', () => {
		const viewer = person({ role: 'viewer', roles: ['viewer'], journal_id: null, journals: [] });

		expect(personRelationshipLines(viewer)).toEqual([strings.admin.readsNothing]);
	});

	it('falls back to roleLabel when the journals array is missing entirely', () => {
		const stale = person({ role: 'viewer', roles: ['viewer'], journal_id: null, journals: [] });
		delete (stale as { journals?: unknown }).journals;

		expect(personRelationshipLines(stale)).toEqual([roleLabel(stale)]);
	});

	it('never adds the fallback for a Steward whose only retired grant is hidden', () => {
		const steward = person({
			role: 'steward',
			roles: ['steward'],
			is_steward: true,
			journal_id: null,
			journals: [journal({ relation: 'reads', retired: true })]
		});

		expect(personRelationshipLines(steward)).toEqual([strings.admin.isSteward]);
	});

	it('never says "reads nothing" for a Journaler-who-also-reads whose only read grant is retired', () => {
		// Handoff risk area 1, at the `personRelationshipLines` layer: `relationshipLabels` is
		// non-empty here (`writesJournal`), so the function must return that directly and never
		// reach the `readsNothing` branch, even though this person does hold the `viewer` role.
		const writerWhoOnceRead = person({
			roles: ['journaler', 'viewer'],
			journals: [
				journal({ relation: 'writes' }),
				journal({
					journal_id: 'j2',
					journaler_display_name: 'Sibling',
					relation: 'reads',
					retired: true
				})
			]
		});

		expect(personRelationshipLines(writerWhoOnceRead)).toEqual([strings.admin.writesJournal]);
	});

	it('says the Viewer reads nothing via the singular `role` fallback when `roles` is empty', () => {
		// Handoff risk area 3: `roles: []` must fall through to `person.role` the same way
		// `roleLabel` and `roleRank` do, and still land on `readsNothing` rather than skipping to
		// the `roleLabel` fallback just because `roles` itself is empty.
		const viewer = person({ role: 'viewer', roles: [], journal_id: null, journals: [] });

		expect(personRelationshipLines(viewer)).toEqual([strings.admin.readsNothing]);
	});

	it('says the Viewer reads nothing via the singular `role` fallback when `roles` is missing entirely', () => {
		const viewer = person({ role: 'viewer', roles: [], journal_id: null, journals: [] });
		delete (viewer as { roles?: unknown }).roles;

		expect(personRelationshipLines(viewer)).toEqual([strings.admin.readsNothing]);
	});
});

describe('personSummary', () => {
	it('joins the named relationships instead of the generic role label', () => {
		const viewer = person({
			role: 'viewer',
			roles: ['viewer'],
			journal_id: null,
			journals: [
				journal({ journal_id: 'j2', journaler_display_name: 'Sibling', relation: 'reads' })
			]
		});

		expect(personSummary(viewer)).toBe(strings.admin.readsJournal('Sibling'));
	});

	it('says the Viewer reads nothing rather than "Reads the journal" when no grant is live', () => {
		const viewer = person({
			role: 'viewer',
			roles: ['viewer'],
			journal_id: null,
			journals: []
		});

		expect(personSummary(viewer)).toBe(strings.admin.readsNothing);
	});

	it('joins every relationship, not just the first, for someone holding all three', () => {
		// `relationshipLabels` itself is covered for ordering above; this closes the gap that no
		// test exercised `personSummary`'s join of more than one label — the exact shape the
		// people-list row renders for a Steward who also writes and reads.
		const person3 = person({
			roles: ['journaler', 'viewer', 'steward'],
			is_steward: true,
			journals: [
				journal({ relation: 'writes' }),
				journal({ journal_id: 'j2', journaler_display_name: 'Sibling', relation: 'reads' })
			]
		});

		expect(personSummary(person3)).toBe(
			strings.admin.roleJoin([
				strings.admin.writesJournal,
				strings.admin.readsJournal('Sibling'),
				strings.admin.isSteward
			])
		);
	});
});
