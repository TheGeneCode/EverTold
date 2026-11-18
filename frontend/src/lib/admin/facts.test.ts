import { describe, expect, it } from 'vitest';
import { describeFact, FACT_GROUPS, groupFacts, suggestions } from '#lib/admin/facts.ts';
import { makeFact } from '#lib/sync/test-helpers.ts';
import { strings } from '#lib/strings.ts';

/**
 * `#lib/admin/facts.ts` grouping is the panel's only source of truth for what appears in the
 * Details table vs. the Suggestions inbox — `factsPage.svelte.test.ts` only ever mounts it with
 * two or three facts. These pin the pure functions directly against the shapes the handoff
 * flagged: a fact with both a role and a relation, an unknown relation, and ordering stability.
 */

describe('groupFacts', () => {
	it('excludes a suggested fact from every section', () => {
		const suggested = makeFact({ relation: 'sibling', status: 'suggested', name: 'Ruth' });

		expect(groupFacts([suggested])).toEqual([]);
	});

	it('excludes a soft-deleted fact', () => {
		const trashed = makeFact({
			role: 'hometown',
			kind: 'place',
			deleted_at: '2026-01-02T00:00:00Z'
		});

		expect(groupFacts([trashed])).toEqual([]);
	});

	it('a fact with both a role and a relation lands only in the role group', () => {
		const malformed = makeFact({ role: 'self', relation: 'spouse', name: 'Marjorie' });

		const groups = groupFacts([malformed]);

		expect(groups).toHaveLength(1);
		expect(groups[0]!.key).toBe('self');
	});

	it('a fact whose relation is not in the server enum is dropped from every group, not defaulted', () => {
		// Simulates a value the client's Relation union does not model — belongsTo only ever
		// matches a FACT_GROUPS entry built from RELATIONS, so a typo/newer-enum value has
		// nowhere to land and silently disappears from the Details table.
		const unknown = makeFact({ role: null, relation: 'cousin' as never, name: 'Pat' });

		expect(groupFacts([unknown])).toEqual([]);
	});

	it('omits an empty section entirely rather than listing it with nothing in it', () => {
		const alan = makeFact({ relation: 'sibling', name: 'Alan' });

		const groups = groupFacts([alan]);

		expect(groups.map((group) => group.key)).toEqual(['sibling']);
		expect(groups.every((group) => group.facts.length > 0)).toBe(true);
	});

	it('orders the singleton roles ahead of relation groups, in FACT_GROUPS order', () => {
		const alan = makeFact({ id: 'f-alan', relation: 'sibling', name: 'Alan' });
		const dayton = makeFact({ id: 'f-town', role: 'hometown', kind: 'place', name: 'Dayton' });
		const marjorie = makeFact({ id: 'f-self', role: 'self', name: 'Marjorie' });

		const groups = groupFacts([alan, dayton, marjorie]);

		expect(groups.map((group) => group.key)).toEqual(['self', 'hometown', 'sibling']);
	});

	it('sorts a group’s members with the shared compareFacts (oldest birth year first)', () => {
		const younger = makeFact({ id: 'f-a', relation: 'child', name: 'Tom', birth_year: 1950 });
		const older = makeFact({ id: 'f-b', relation: 'child', name: 'Ruth', birth_year: 1944 });

		const groups = groupFacts([younger, older]);

		expect(groups[0]!.facts.map((fact) => fact.id)).toEqual(['f-b', 'f-a']);
	});
});

describe('suggestions', () => {
	it('lists only suggested, live facts, oldest first', () => {
		const older = makeFact({
			id: 'f-old',
			status: 'suggested',
			relation: 'sibling',
			created_at: '2026-01-01T00:00:00Z'
		});
		const newer = makeFact({
			id: 'f-new',
			status: 'suggested',
			relation: 'sibling',
			created_at: '2026-01-02T00:00:00Z'
		});
		const confirmed = makeFact({ id: 'f-conf', status: 'confirmed', relation: 'sibling' });
		const trashedSuggestion = makeFact({
			id: 'f-trashed',
			status: 'suggested',
			relation: 'sibling',
			deleted_at: '2026-01-03T00:00:00Z'
		});

		const result = suggestions([newer, older, confirmed, trashedSuggestion]);

		expect(result.map((fact) => fact.id)).toEqual(['f-old', 'f-new']);
	});

	it('is stable when two suggestions share the same created_at', () => {
		const first = makeFact({ id: 'f-1', status: 'suggested', created_at: '2026-01-01T00:00:00Z' });
		const second = makeFact({ id: 'f-2', status: 'suggested', created_at: '2026-01-01T00:00:00Z' });

		expect(suggestions([first, second]).map((fact) => fact.id)).toEqual(['f-1', 'f-2']);
	});
});

describe('describeFact', () => {
	it('names the year when there is one', () => {
		const alan = makeFact({ relation: 'sibling', name: 'Alan', birth_year: 1938 });

		expect(describeFact(alan)).toBe(
			`${strings.prompts.relationLabels['sibling']} — ${strings.facts.summaryNamedYear('Alan', 1938)}`
		);
	});

	it('omits the year when there is none', () => {
		const alan = makeFact({ relation: 'sibling', name: 'Alan', birth_year: null });

		expect(describeFact(alan)).toBe(`${strings.prompts.relationLabels['sibling']} — Alan`);
	});

	it('falls back to the generic Details heading for a fact matching no known group', () => {
		const unknown = makeFact({ role: null, relation: 'cousin' as never, name: 'Pat' });

		expect(describeFact(unknown)).toBe(`${strings.facts.detailsHeading} — Pat`);
	});

	it('FACT_GROUPS carries the two singleton roles ahead of every relation', () => {
		expect(FACT_GROUPS[0]!.role).toBe('self');
		expect(FACT_GROUPS[1]!.role).toBe('hometown');
		expect(FACT_GROUPS.slice(2).every((group) => group.relation !== null)).toBe(true);
	});
});
