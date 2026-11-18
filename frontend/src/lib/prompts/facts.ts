/**
 * Life facts, resolved once into the immutable value the template engine reads.
 *
 * **Counterpart: `backend/src/evertold/prompts/facts.py`.** A literal translation — same names,
 * same eligibility rule, same sort key — pinned by `shared/template-cases.json`, which both
 * stacks execute.
 *
 * `buildContext` is the *only* place that decides which facts are eligible: confirmed and not
 * tombstoned. A Viewer's unconfirmed suggestion never personalizes anything.
 */

import type { LifeFact, Relation } from '#lib/api/facts.ts';

// `life_fact.role` values with exactly one meaningful holder per journal. Anything else is a
// collection member, keyed by `relation`.
export const ROLE_SELF = 'self';
export const ROLE_HOMETOWN = 'hometown';

/**
 * Every relation the server's `Relation` enum defines, in its declaration order
 * (`backend/src/evertold/models/misc.py`). Kept in step with the `Relation` union in
 * `#lib/api/facts.ts`; a new relation must be added in both places.
 */
export const RELATIONS: readonly Relation[] = [
	'sibling',
	'child',
	'spouse',
	'parent',
	'friend',
	'pet',
	'other'
];

/** One fact, flattened to what a template may read about it. */
export interface FactRef {
	readonly id: string;
	readonly name: string;
	readonly birth_year: number | null;
	readonly death_year: number | null;
	readonly start_year: number | null;
	readonly end_year: number | null;
}

/**
 * Everything the engine may know about one journal. Immutable and cheap to build.
 *
 * A plain object rather than a class: this value is handed to Svelte 5 runes state and passed
 * as a prop, and a class with methods survives neither `$state` proxying nor a structured
 * clone intact. `collection(relation)` is therefore the free function `collectionOf` below.
 */
export interface FactContext {
	readonly name: string | null;
	readonly birth_year: number | null;
	readonly hometown: string | null;
	readonly spouse: string | null;
	readonly self_fact_id: string | null;
	readonly hometown_fact_id: string | null;
	readonly spouse_fact_id: string | null;
	/**
	 * Keyed by relation ("sibling", "child", …). Every relation in `RELATIONS` is present,
	 * possibly as an empty array, so a lookup never needs a fallback at the call site — but
	 * `collectionOf` still supplies one, because a context rebuilt from a wire payload
	 * (the conformance fixture does exactly this) may carry only the keys it cared about.
	 */
	readonly collections: Readonly<Record<string, readonly FactRef[]>>;
}

function emptyCollections(): Record<string, readonly FactRef[]> {
	return Object.fromEntries(RELATIONS.map((relation) => [relation, []]));
}

export const EMPTY_CONTEXT: FactContext = {
	name: null,
	birth_year: null,
	hometown: null,
	spouse: null,
	self_fact_id: null,
	hometown_fact_id: null,
	spouse_fact_id: null,
	collections: emptyCollections()
};

/** The members of one collection, or an empty list when the journal has nobody in it. */
export function collectionOf(context: FactContext, relation: string): readonly FactRef[] {
	return context.collections[relation] ?? [];
}

/** Confirmed and live. A Viewer's unconfirmed suggestion never personalizes anything. */
function isEligible(fact: LifeFact): boolean {
	return fact.deleted_at === null && fact.status === 'confirmed';
}

// Python compares names with `str.casefold()`, which is locale-independent. `localeCompare`
// is not, so the locale and the sensitivity are both pinned here rather than left to whatever
// the runtime's default happens to be — otherwise the fan-out order would differ between an
// elder's phone and the test machine, and the two engines would disagree on which sibling
// gets asked about first.
const NAME_COLLATOR = new Intl.Collator('en', { sensitivity: 'base' });

/**
 * Oldest first, unknown years last, then by name then id.
 *
 * Deterministic ordering is not cosmetic: fan-out queues one prompt per member in this order,
 * and the conformance fixture pins the resulting sequence exactly. Exported so the guided form
 * and the Steward's panel list a collection in the very order it will be asked about — one
 * comparator, not three that drift.
 */
export function compareFacts(a: LifeFact, b: LifeFact): number {
	const aKnown = a.birth_year === null ? 1 : 0;
	const bKnown = b.birth_year === null ? 1 : 0;
	if (aKnown !== bKnown) return aKnown - bKnown;

	const aYear = a.birth_year ?? 0;
	const bYear = b.birth_year ?? 0;
	if (aYear !== bYear) return aYear - bYear;

	const byName = NAME_COLLATOR.compare(a.name, b.name);
	if (byName !== 0) return byName;

	return a.id < b.id ? -1 : a.id > b.id ? 1 : 0;
}

function toRef(fact: LifeFact): FactRef {
	return {
		id: fact.id,
		name: fact.name,
		birth_year: fact.birth_year,
		death_year: fact.death_year,
		start_year: fact.start_year,
		end_year: fact.end_year
	};
}

/**
 * Resolve a journal's life facts into a `FactContext`.
 *
 * Singletons (`self`, `hometown`) take the first eligible fact in sort order when a journal
 * somehow holds two — a Steward correcting a duplicate should see a stable answer, not one
 * that flips between renders.
 */
export function buildContext(facts: readonly LifeFact[]): FactContext {
	const eligible = facts.filter(isEligible).sort(compareFacts);

	const collections: Record<string, FactRef[]> = Object.fromEntries(
		RELATIONS.map((relation) => [relation, [] as FactRef[]])
	);
	let selfFact: LifeFact | null = null;
	let hometownFact: LifeFact | null = null;

	for (const fact of eligible) {
		if (fact.role === ROLE_SELF && selfFact === null) {
			selfFact = fact;
			continue;
		}
		if (fact.role === ROLE_HOMETOWN && hometownFact === null) {
			hometownFact = fact;
			continue;
		}
		if (fact.relation !== null) {
			// A relation the client does not model yet still gets a bucket rather than being
			// dropped on the floor, matching Python's dict-of-every-enum-member.
			(collections[fact.relation] ??= []).push(toRef(fact));
		}
	}

	const spouses = collections['spouse'] ?? [];
	const firstSpouse = spouses.length > 0 ? spouses[0] : null;

	return {
		name: selfFact?.name ?? null,
		birth_year: selfFact?.birth_year ?? null,
		hometown: hometownFact?.name ?? null,
		spouse: firstSpouse?.name ?? null,
		self_fact_id: selfFact?.id ?? null,
		hometown_fact_id: hometownFact?.id ?? null,
		spouse_fact_id: firstSpouse?.id ?? null,
		collections
	};
}
