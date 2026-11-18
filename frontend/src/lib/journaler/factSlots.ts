/**
 * The five things the guided form asks an elder about, as data rather than markup.
 *
 * `FactForm.svelte` walks this list one card at a time and the `/about` read-back list renders
 * the same list as answers, so a sixth slot is one entry here rather than an edit in two
 * places. Which `life_fact` row a slot writes is part of the definition: the engine only ever
 * sees `role`/`relation`, and this is the single table that maps a plain-language question onto
 * them.
 */

import type { LifeFact, LifeFactKind, Relation } from '#lib/api/facts.ts';
import { compareFacts, ROLE_HOMETOWN, ROLE_SELF } from '#lib/prompts/facts.ts';
import { strings } from '#lib/strings.ts';

export type SlotId = 'birth' | 'hometown' | 'spouse' | 'siblings' | 'children';

export interface SlotDef {
	readonly id: SlotId;
	/** A repeating "add another" list rather than a single answer. */
	readonly repeating: boolean;
	/** Whether the elder types the fact's `name`. False for `birth`, which is only a year. */
	readonly asksName: boolean;
	readonly asksYear: boolean;
	readonly question: string;
	/** The control's own label, read after the question. */
	readonly nameLabel: string;
	/** How the read-back list names this slot. A statement, not a question. */
	readonly summaryLabel: string;
	readonly kind: LifeFactKind;
	readonly role: string | null;
	readonly relation: Relation | null;
}

/**
 * Birth first because `{age_in(…)}` and `{year_when_age(…)}` are worthless without it, then
 * hometown, then the people. Siblings before children matches how the elder's own life ran.
 */
export const SLOTS: readonly SlotDef[] = [
	{
		id: 'birth',
		repeating: false,
		// The `self` fact's `name` is the Journaler's own display name, which the app already
		// knows — asking an elder to type their own name would be an insult and a typo risk.
		asksName: false,
		asksYear: true,
		question: strings.facts.birthQuestion,
		nameLabel: strings.facts.birthLabel,
		summaryLabel: strings.facts.summaryBirth,
		kind: 'person',
		role: ROLE_SELF,
		relation: null
	},
	{
		id: 'hometown',
		repeating: false,
		asksName: true,
		asksYear: false,
		question: strings.facts.hometownQuestion,
		nameLabel: strings.facts.hometownLabel,
		summaryLabel: strings.facts.summaryHometown,
		kind: 'place',
		role: ROLE_HOMETOWN,
		relation: null
	},
	{
		id: 'spouse',
		repeating: false,
		asksName: true,
		asksYear: true,
		question: strings.facts.spouseQuestion,
		nameLabel: strings.facts.spouseLabel,
		summaryLabel: strings.facts.summarySpouse,
		kind: 'person',
		role: null,
		relation: 'spouse'
	},
	{
		id: 'siblings',
		repeating: true,
		asksName: true,
		asksYear: true,
		question: strings.facts.siblingsQuestion,
		nameLabel: strings.facts.siblingsLabel,
		summaryLabel: strings.facts.summarySiblings,
		kind: 'person',
		role: null,
		relation: 'sibling'
	},
	{
		id: 'children',
		repeating: true,
		asksName: true,
		asksYear: true,
		question: strings.facts.childrenQuestion,
		nameLabel: strings.facts.childrenLabel,
		summaryLabel: strings.facts.summaryChildren,
		kind: 'person',
		role: null,
		relation: 'child'
	}
];

/**
 * The elder's own facts for one slot, in the order they will be asked about.
 *
 * Confirmed and live only, the same gate `buildContext` applies: a Viewer's unconfirmed
 * suggestion is not something to show an elder as though they had said it. Suggestions have
 * their own read, on the Steward's panel.
 */
export function factsForSlot(slot: SlotDef, facts: readonly LifeFact[]): LifeFact[] {
	return facts
		.filter(
			(fact) => fact.deleted_at === null && fact.status === 'confirmed' && matches(slot, fact)
		)
		.sort(compareFacts);
}

function matches(slot: SlotDef, fact: LifeFact): boolean {
	if (slot.role !== null) return fact.role === slot.role;
	return fact.role === null && fact.relation === slot.relation;
}

/** "Alan (1938), Ruth (1944)" — what the read-back list shows next to the slot's label. */
export function summarize(slot: SlotDef, facts: readonly LifeFact[]): string {
	const own = factsForSlot(slot, facts);
	if (own.length === 0) return strings.facts.summaryNothing;
	// The birth slot's answer *is* the year; the fact's name is the elder's own, which the
	// heading above already said.
	if (!slot.asksName) {
		const year = own[0]?.birth_year;
		return year === null || year === undefined ? strings.facts.summaryNothing : `${year}`;
	}
	return own.map(describe).join(', ');
}

function describe(fact: LifeFact): string {
	return fact.birth_year === null
		? fact.name
		: strings.facts.summaryNamedYear(fact.name, fact.birth_year);
}
