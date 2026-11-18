import { describe, expect, it } from 'vitest';
import type { Relation } from '#lib/api/facts.ts';
import {
	buildContext,
	collectionOf,
	EMPTY_CONTEXT,
	RELATIONS,
	ROLE_HOMETOWN,
	ROLE_SELF
} from '#lib/prompts/facts.ts';
import { fact, hometown, member, self } from '#lib/prompts/test-helpers.ts';

describe('buildContext eligibility', () => {
	it('buildContext excludes suggestions and tombstones', () => {
		const context = buildContext([
			self('Marjorie', 1942),
			hometown('Dayton'),
			member('fact-alan', 'Alan', 'sibling', 1938),
			// A Viewer's guess, never confirmed by the Steward.
			fact({ id: 'fact-guess', name: 'Sally', relation: 'sibling', status: 'suggested' }),
			// Soft-deleted: still on the row, never in a render.
			fact({
				id: 'fact-gone',
				name: 'Gone',
				relation: 'sibling',
				deleted_at: '2026-02-01T00:00:00Z'
			})
		]);

		expect(collectionOf(context, 'sibling').map((ref) => ref.name)).toEqual(['Alan']);
		expect(context.name).toBe('Marjorie');
		expect(context.hometown).toBe('Dayton');
	});

	it('ignores a tombstoned singleton rather than using its name', () => {
		const context = buildContext([
			fact({
				id: 'fact-self',
				name: 'Marjorie',
				role: ROLE_SELF,
				deleted_at: '2026-02-01T00:00:00Z'
			}),
			fact({ id: 'fact-town', name: 'Dayton', role: ROLE_HOMETOWN, status: 'suggested' })
		]);

		expect(context.name).toBeNull();
		expect(context.self_fact_id).toBeNull();
		expect(context.hometown).toBeNull();
	});
});

describe('buildContext ordering', () => {
	it('sorts oldest first with unknown birth years last', () => {
		const context = buildContext([
			member('fact-ruth', 'Ruth', 'sibling', 1944),
			member('fact-june', 'June', 'sibling', null),
			member('fact-alan', 'Alan', 'sibling', 1938)
		]);

		expect(collectionOf(context, 'sibling').map((ref) => ref.name)).toEqual([
			'Alan',
			'Ruth',
			'June'
		]);
	});

	it('breaks a same-year tie on the name, case-insensitively, then on the id', () => {
		const context = buildContext([
			member('fact-b', 'beatrice', 'sibling', 1940),
			member('fact-a', 'Albert', 'sibling', 1940),
			member('fact-z', 'Albert', 'sibling', 1940)
		]);

		expect(collectionOf(context, 'sibling').map((ref) => ref.id)).toEqual([
			'fact-a',
			'fact-z',
			'fact-b'
		]);
	});

	it('takes the first eligible holder when a singleton role is duplicated', () => {
		const context = buildContext([
			fact({ id: 'fact-second', name: 'Madge', role: ROLE_SELF, birth_year: 1950 }),
			fact({ id: 'fact-first', name: 'Marjorie', role: ROLE_SELF, birth_year: 1942 })
		]);

		expect(context.name).toBe('Marjorie');
		expect(context.birth_year).toBe(1942);
	});

	it('takes the oldest spouse as the scalar `{spouse}`', () => {
		const context = buildContext([
			member('fact-second', 'Bernard', 'spouse', 1950),
			member('fact-first', 'Harold', 'spouse', 1940)
		]);

		expect(context.spouse).toBe('Harold');
		expect(context.spouse_fact_id).toBe('fact-first');
	});

	it('takes the first eligible holder when the hometown role is duplicated', () => {
		const context = buildContext([
			fact({ id: 'fact-second-town', name: 'Reno', role: ROLE_HOMETOWN, birth_year: null }),
			fact({ id: 'fact-first-town', name: 'Dayton', role: ROLE_HOMETOWN, birth_year: null })
		]);

		// Both have `birth_year: null`, so sort order falls through to name, and "Dayton" sorts
		// before "Reno" -- the point being that the *first in sort order* wins, not the first in
		// input order (which was Reno).
		expect(context.hometown).toBe('Dayton');
		expect(context.hometown_fact_id).toBe('fact-first-town');
	});

	it('does not mutate the caller-supplied array', () => {
		const facts = [
			member('fact-ruth', 'Ruth', 'sibling', 1944),
			member('fact-alan', 'Alan', 'sibling', 1938)
		];

		buildContext(facts);

		expect(facts.map((row) => row.id)).toEqual(['fact-ruth', 'fact-alan']);
	});
});

describe('a relation the client does not model', () => {
	it('still gets a bucket rather than being dropped on the floor', () => {
		const context = buildContext([
			self('Marjorie', 1942),
			// `relation` is typed as the `Relation` union, but the wire payload is JSON -- a
			// server that has grown a relation this build has not shipped yet must still land
			// somewhere reachable, matching Python's dict-of-every-enum-member.
			fact({ id: 'fact-mentor', name: 'Coach Lee', relation: 'mentor' as Relation })
		]);

		expect(collectionOf(context, 'mentor').map((ref) => ref.name)).toEqual(['Coach Lee']);
		// The pre-declared relations are unaffected.
		expect(collectionOf(context, 'sibling')).toEqual([]);
	});
});

describe('an orphan fact (neither a singleton role nor a relation)', () => {
	it('is silently excluded rather than crashing or contaminating a collection', () => {
		const context = buildContext([
			self('Marjorie', 1942),
			member('fact-alan', 'Alan', 'sibling', 1938),
			// role: null, relation: null -- a malformed or half-migrated row.
			fact({ id: 'fact-orphan', name: 'Ghost' })
		]);

		expect(context.name).toBe('Marjorie');
		expect(collectionOf(context, 'sibling').map((ref) => ref.name)).toEqual(['Alan']);
		for (const relation of RELATIONS) {
			expect(collectionOf(context, relation).map((ref) => ref.name)).not.toContain('Ghost');
		}
	});
});

describe('the empty context', () => {
	it('EMPTY_CONTEXT carries a bucket for every relation', () => {
		for (const relation of RELATIONS) {
			expect(collectionOf(EMPTY_CONTEXT, relation)).toEqual([]);
		}
	});

	it('collectionOf answers for a relation nobody has, and for one nobody models', () => {
		expect(collectionOf(buildContext([]), 'pet')).toEqual([]);
		expect(collectionOf(EMPTY_CONTEXT, 'not-a-relation')).toEqual([]);
	});
});
