/**
 * How the Steward's facts panel divides a journal's life facts into sections.
 *
 * Pure functions over the REST payload, the same shape as `#lib/admin/prompts.ts` — the page
 * stays markup, and the grouping is testable without mounting anything.
 */

import type { LifeFact, LifeFactKind, Relation } from '#lib/api/facts.ts';
import { compareFacts, RELATIONS, ROLE_HOMETOWN, ROLE_SELF } from '#lib/prompts/facts.ts';
import { relationLabel } from '#lib/prompts/labels.ts';
import { strings } from '#lib/strings.ts';

/** One section of the Details table, and one option in the "Add a detail" picker. */
export interface FactGroup {
	/** `self`, `hometown`, or a relation name. Stable enough to key an option list on. */
	readonly key: string;
	readonly heading: string;
	readonly kind: LifeFactKind;
	readonly role: string | null;
	readonly relation: Relation | null;
}

/**
 * Every group a fact can belong to: the two singleton roles first, then the relations in the
 * server's own enum order (`RELATIONS`), so the panel and the engine name them the same way.
 */
export const FACT_GROUPS: readonly FactGroup[] = [
	{
		key: ROLE_SELF,
		heading: strings.facts.roleSelfHeading,
		kind: 'person',
		role: ROLE_SELF,
		relation: null
	},
	{
		key: ROLE_HOMETOWN,
		heading: strings.facts.roleHometownHeading,
		kind: 'place',
		role: ROLE_HOMETOWN,
		relation: null
	},
	...RELATIONS.map((relation) => ({
		key: relation,
		heading: relationLabel(relation),
		kind: personKind(relation),
		role: null,
		relation
	}))
];

/** A pet is not a `person`; nothing else in the enum is anything but. */
function personKind(relation: Relation): LifeFactKind {
	return relation === 'pet' || relation === 'other' ? 'freeform' : 'person';
}

/** A section with something in it. Empty groups are offered to add into, never listed. */
export interface PopulatedGroup extends FactGroup {
	readonly facts: readonly LifeFact[];
}

function isLive(fact: LifeFact): boolean {
	return fact.deleted_at === null;
}

function belongsTo(group: FactGroup, fact: LifeFact): boolean {
	if (group.role !== null) return fact.role === group.role;
	return fact.role === null && fact.relation === group.relation;
}

/**
 * The confirmed facts, in section order, each section sorted the way it will be asked about.
 *
 * Suggestions are deliberately absent: they belong to the inbox above, where the only two
 * things that can be done with one are Confirm and Decline.
 */
export function groupFacts(facts: readonly LifeFact[]): PopulatedGroup[] {
	const confirmed = facts.filter((fact) => isLive(fact) && fact.status === 'confirmed');
	return FACT_GROUPS.map((group) => ({
		...group,
		facts: confirmed.filter((fact) => belongsTo(group, fact)).sort(compareFacts)
	})).filter((group) => group.facts.length > 0);
}

/** The Viewer proposals waiting on somebody, oldest first — the order they arrived in. */
export function suggestions(facts: readonly LifeFact[]): LifeFact[] {
	return facts
		.filter((fact) => isLive(fact) && fact.status === 'suggested')
		.sort((a, b) => (a.created_at < b.created_at ? -1 : a.created_at > b.created_at ? 1 : 0));
}

/** "brothers and sisters — Ruth", for the one line a suggestion gets in the inbox. */
export function describeFact(fact: LifeFact): string {
	const group = FACT_GROUPS.find((candidate) => belongsTo(candidate, fact));
	const heading = group?.heading ?? strings.facts.detailsHeading;
	return fact.birth_year === null
		? `${heading} — ${fact.name}`
		: `${heading} — ${strings.facts.summaryNamedYear(fact.name, fact.birth_year)}`;
}
