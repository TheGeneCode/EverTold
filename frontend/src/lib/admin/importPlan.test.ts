import { describe, expect, it } from 'vitest';
import {
	decisionProblem,
	defaultDecisions,
	isNoOp,
	localPeopleOptions,
	matchLabel,
	planSummary
} from '#lib/admin/importPlan.ts';
import type { ImportCounts, ImportDecision, ImportPerson, ImportPlan } from '#lib/api/imports.ts';
import { strings } from '#lib/strings.ts';

function counts(overrides: Partial<ImportCounts> = {}): ImportCounts {
	return { new: 0, updated: 0, identical: 0, conflict: 0, ...overrides };
}

function plan(totals: Partial<ImportCounts> = {}, people: ImportPerson[] = []): ImportPlan {
	return {
		format_version: 1,
		archive_instance_id: 'inst-a',
		local_instance_id: 'inst-b',
		same_lineage: false,
		journal_id: 'j1',
		journal_title: "Ruth's journal",
		journaler_display_name: 'Ruth',
		generated_at: '2026-08-01T00:00:00Z',
		totals: counts(totals),
		by_collection: {},
		conflicts: [],
		replacements: [],
		people
	};
}

function person(overrides: Partial<ImportPerson> = {}): ImportPerson {
	return {
		archive_person_id: 'p1',
		display_name: 'Ruth',
		match: 'by_id',
		local_person_id: 'p1',
		is_journaler: true,
		has_grant_in_archive: false,
		suggested_action: 'map',
		suggested_restore_grant: false,
		new_audiences: [],
		...overrides
	};
}

describe('planSummary', () => {
	it('reads as a sentence', () => {
		expect(planSummary(plan({ new: 3, identical: 1, conflict: 1 }))).toBe(
			'3 new memories, 1 already here, 1 needs your decision.'
		);
	});

	it('handles a no-op', () => {
		expect(planSummary(plan({ identical: 5 }))).toBe(strings.importArchive.summaryAllIdentical);
	});

	it('reads a totally empty archive the same as "all identical" (0/0/0/0)', () => {
		expect(planSummary(plan())).toBe(strings.importArchive.summaryAllIdentical);
	});
});

describe('isNoOp', () => {
	it('is true when everything is already identical', () => {
		expect(isNoOp(plan({ identical: 5 }))).toBe(true);
	});

	it('is false when anything is new', () => {
		expect(isNoOp(plan({ identical: 5, new: 1 }))).toBe(false);
	});

	it('is true for a totally empty archive (0/0/0/0), same bucket as "all identical"', () => {
		expect(isNoOp(plan())).toBe(true);
	});
});

describe('localPeopleOptions', () => {
	it('is empty when nobody has a local match', () => {
		const people = [
			person({ archive_person_id: 'p1', local_person_id: null, match: 'none' }),
			person({ archive_person_id: 'p2', local_person_id: null, match: 'ambiguous' })
		];

		expect(localPeopleOptions(people)).toEqual([]);
	});

	it('dedupes a local id shared by two archive people, keeping the first label seen', () => {
		const people = [
			person({ archive_person_id: 'p1', display_name: 'Ruth', local_person_id: 'local-1' }),
			person({ archive_person_id: 'p2', display_name: 'Ruthie', local_person_id: 'local-1' })
		];

		expect(localPeopleOptions(people)).toEqual([{ id: 'local-1', label: 'Ruth' }]);
	});

	it("never surfaces an ambiguous match's own candidates, since their local_person_id is null", () => {
		// Boundary from risk item 2: an `ambiguous` match's two real candidates simply never
		// appear here unless some *other* archive person's own suggested match happens to share
		// one of those local ids — there is no per-person candidate list, only this global pool.
		const ambiguous = person({
			archive_person_id: 'p1',
			match: 'ambiguous',
			local_person_id: null,
			suggested_action: 'create'
		});

		expect(localPeopleOptions([ambiguous])).toEqual([]);
	});
});

describe('defaultDecisions', () => {
	it('leaves grants unticked unless already held', () => {
		const people = [
			person({
				archive_person_id: 'a1',
				suggested_action: 'map',
				local_person_id: 'l1',
				has_grant_in_archive: true,
				suggested_restore_grant: false
			})
		];

		expect(defaultDecisions(people)).toEqual([
			{ archive_person_id: 'a1', action: 'map', local_person_id: 'l1', restore_grant: false }
		]);
	});

	it('honours an unticked suggestion for someone gaining a new audience', () => {
		const people = [
			person({
				archive_person_id: 'a1',
				suggested_action: 'map',
				local_person_id: 'l1',
				has_grant_in_archive: true,
				suggested_restore_grant: false,
				new_audiences: ['X']
			})
		];

		expect(defaultDecisions(people)[0].restore_grant).toBe(false);
	});

	it('ticks the grant when the server already suggests restoring it', () => {
		const people = [
			person({
				archive_person_id: 'a1',
				suggested_action: 'map',
				local_person_id: 'l1',
				has_grant_in_archive: true,
				suggested_restore_grant: true
			})
		];

		expect(defaultDecisions(people)[0].restore_grant).toBe(true);
	});

	it('defaults a non-map suggestion to create, with no local person or grant', () => {
		const people = [
			person({ archive_person_id: 'a2', suggested_action: 'create', local_person_id: null })
		];

		expect(defaultDecisions(people)).toEqual([
			{ archive_person_id: 'a2', action: 'create', local_person_id: null, restore_grant: false }
		]);
	});
});

describe('matchLabel', () => {
	it('covers all four matches with distinct plain-language strings', () => {
		const labels = (['by_id', 'by_name', 'ambiguous', 'none'] as const).map((match) =>
			matchLabel(person({ match }))
		);

		expect(new Set(labels).size).toBe(4);
		for (const label of labels) {
			expect(label).not.toMatch(/^(by_id|by_name|ambiguous|none)$/);
		}
	});
});

describe('decisionProblem', () => {
	const journaler = person({ archive_person_id: 'j', is_journaler: true, local_person_id: 'jl' });
	const viewer1 = person({
		archive_person_id: 'v1',
		is_journaler: false,
		local_person_id: 'lv1',
		match: 'by_name'
	});
	const viewer2 = person({
		archive_person_id: 'v2',
		is_journaler: false,
		local_person_id: null,
		match: 'none',
		suggested_action: 'create'
	});
	const people = [journaler, viewer1, viewer2];

	function decision(overrides: Partial<ImportDecision>): ImportDecision {
		return {
			archive_person_id: 'v1',
			action: 'map',
			local_person_id: 'lv1',
			restore_grant: false,
			...overrides
		};
	}

	it('blocks skipping the journaler, naming them', () => {
		const decisions: ImportDecision[] = [
			decision({ archive_person_id: 'j', action: 'skip', local_person_id: null }),
			decision({ archive_person_id: 'v1' }),
			decision({ archive_person_id: 'v2', action: 'create', local_person_id: null })
		];

		const problem = decisionProblem(people, decisions);
		expect(problem).not.toBeNull();
		expect(problem).toContain(journaler.display_name);
	});

	it('blocks a double map onto the same local person', () => {
		const decisions: ImportDecision[] = [
			decision({ archive_person_id: 'j', action: 'map', local_person_id: 'jl' }),
			decision({ archive_person_id: 'v1', action: 'map', local_person_id: 'jl' }),
			decision({ archive_person_id: 'v2', action: 'create', local_person_id: null })
		];

		expect(decisionProblem(people, decisions)).not.toBeNull();
	});

	it('blocks a map with no target', () => {
		const decisions: ImportDecision[] = [
			decision({ archive_person_id: 'j', action: 'map', local_person_id: 'jl' }),
			decision({ archive_person_id: 'v1', action: 'map', local_person_id: null }),
			decision({ archive_person_id: 'v2', action: 'create', local_person_id: null })
		];

		expect(decisionProblem(people, decisions)).not.toBeNull();
	});

	it('passes a coherent set of decisions', () => {
		const decisions: ImportDecision[] = [
			decision({ archive_person_id: 'j', action: 'map', local_person_id: 'jl' }),
			decision({ archive_person_id: 'v1', action: 'map', local_person_id: 'lv1' }),
			decision({ archive_person_id: 'v2', action: 'create', local_person_id: null })
		];

		expect(decisionProblem(people, decisions)).toBeNull();
	});

	it('allows a non-map, non-skip action for the journaler (create is fine, only skip is blocked)', () => {
		const decisions: ImportDecision[] = [
			decision({ archive_person_id: 'j', action: 'create', local_person_id: null }),
			decision({ archive_person_id: 'v1', action: 'create', local_person_id: null }),
			decision({ archive_person_id: 'v2', action: 'create', local_person_id: null })
		];

		expect(decisionProblem(people, decisions)).toBeNull();
	});

	it('blocks mapping an ambiguous match onto a real local id that no plan person exposed (risk item 2)', () => {
		// v2 has no local_person_id of its own (an ambiguous or brand-new match), but the Steward
		// still knows the *real* local person id from elsewhere in the app and types/selects it
		// anyway. `knownLocalIds` only ever contains ids some plan person's own `local_person_id`
		// surfaced, so even a genuinely correct id here is rejected identically to a made-up one —
		// the two failure modes are indistinguishable to the Steward.
		const decisions: ImportDecision[] = [
			decision({ archive_person_id: 'j', action: 'map', local_person_id: 'jl' }),
			decision({ archive_person_id: 'v1', action: 'map', local_person_id: 'lv1' }),
			decision({
				archive_person_id: 'v2',
				action: 'map',
				local_person_id: 'some-real-but-unlisted-id'
			})
		];

		expect(decisionProblem(people, decisions)).toBe(strings.importArchive.problemMapNeedsTarget);
	});

	it('is permissive (returns null) when decisions is empty, even though people is not', () => {
		// Defensive coverage: nothing here blocks an incomplete decisions array from reading as
		// "coherent" — the loop simply has nothing to iterate. The UI never produces this shape
		// today (defaultDecisions always seeds one entry per person), but the guard itself does
		// not enforce completeness.
		expect(decisionProblem(people, [])).toBeNull();
	});
});
