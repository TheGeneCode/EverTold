import { describe, expect, it } from 'vitest';
import { factsForSlot, SLOTS, summarize } from '#lib/journaler/factSlots.ts';
import { makeFact } from '#lib/sync/test-helpers.ts';
import { strings } from '#lib/strings.ts';

/**
 * `factSlots.ts` has no component wrapped around it in the other specs — `FactForm` and
 * `/about` only ever exercise it through one or two facts at a time. These pin the pure
 * functions directly against the shapes the handoff flagged as untested: two `self` facts, a
 * suggestion that must not appear, a soft-deleted fact, and a relation the client does not
 * model at all.
 */

const BIRTH = SLOTS.find((slot) => slot.id === 'birth')!;
const HOMETOWN = SLOTS.find((slot) => slot.id === 'hometown')!;
const SIBLINGS = SLOTS.find((slot) => slot.id === 'siblings')!;

describe('factsForSlot', () => {
	it('excludes a suggested fact — a Viewer guess is not something to show as though the elder said it', () => {
		const suggested = makeFact({ role: 'self', status: 'suggested', birth_year: 1942 });

		expect(factsForSlot(BIRTH, [suggested])).toEqual([]);
	});

	it('excludes a soft-deleted fact', () => {
		const trashed = makeFact({
			role: 'hometown',
			kind: 'place',
			deleted_at: '2026-01-02T00:00:00Z'
		});

		expect(factsForSlot(HOMETOWN, [trashed])).toEqual([]);
	});

	it('a journal holding two self facts returns both, oldest birth year first', () => {
		const younger = makeFact({ id: 'f-a', role: 'self', birth_year: 1950, name: 'Marjorie' });
		const older = makeFact({ id: 'f-b', role: 'self', birth_year: 1942, name: 'Marjorie' });

		const own = factsForSlot(BIRTH, [younger, older]);

		expect(own.map((fact) => fact.id)).toEqual(['f-b', 'f-a']);
	});

	it('a relation the client does not model at all (pet) matches no defined slot', () => {
		const pet = makeFact({ relation: 'pet', kind: 'freeform', name: 'Whiskers' });

		for (const slot of SLOTS) {
			expect(factsForSlot(slot, [pet])).toEqual([]);
		}
	});

	it('a fact carrying both a role and a relation only matches its role slot', () => {
		// Not a shape the service should ever produce, but the slot matcher only looks at
		// `role` once one is set, so a malformed row cannot silently double-count.
		const malformed = makeFact({ role: 'self', relation: 'spouse', birth_year: 1942 });

		expect(factsForSlot(BIRTH, [malformed])).toHaveLength(1);
		expect(
			factsForSlot(
				SLOTS.find((slot) => slot.id === 'spouse')!,
				[malformed]
			)
		).toEqual([]);
	});
});

describe('summarize', () => {
	it('reports "Not yet" for an empty slot', () => {
		expect(summarize(HOMETOWN, [])).toBe(strings.facts.summaryNothing);
	});

	it('the birth slot summarizes to the bare year', () => {
		const self = makeFact({ role: 'self', birth_year: 1942 });

		expect(summarize(BIRTH, [self])).toBe('1942');
	});

	it('the birth slot reports "Not yet" when the one self fact has no birth year', () => {
		const self = makeFact({ role: 'self', birth_year: null });

		expect(summarize(BIRTH, [self])).toBe(strings.facts.summaryNothing);
	});

	it('a repeating slot joins every member as "Name (year)"', () => {
		const alan = makeFact({ id: 'f-alan', relation: 'sibling', name: 'Alan', birth_year: 1938 });
		const ruth = makeFact({ id: 'f-ruth', relation: 'sibling', name: 'Ruth', birth_year: 1944 });

		expect(summarize(SIBLINGS, [ruth, alan])).toBe('Alan (1938), Ruth (1944)');
	});

	it('a member with no birth year is named without a trailing "(undefined)"', () => {
		const alan = makeFact({ relation: 'sibling', name: 'Alan', birth_year: null });

		expect(summarize(SIBLINGS, [alan])).toBe('Alan');
	});
});
