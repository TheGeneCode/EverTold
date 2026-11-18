/**
 * Plain-language names for the engine's vocabulary.
 *
 * `template.ts` reports what is missing in its own terms — `hometown`, `each sibling`,
 * `age_in(1972)`. None of those words may reach an elder (UX-PRINCIPLES §13), and both the
 * composer's preview and the variable helper need the same translation, so it lives here once
 * rather than twice.
 */

import { strings } from '#lib/strings.ts';

/** "sibling" -> "brothers and sisters". Unknown relations fall back to themselves. */
export function relationLabel(relation: string): string {
	return strings.prompts.relationLabels[relation] ?? relation;
}

/**
 * One `missing` entry from a render -> the words an elder would use for it.
 *
 * Handles all three shapes the engine emits: a bare scalar (`hometown`), a call with its
 * argument (`age_in(1972)`), and a fan-out marker (`each sibling`).
 */
export function missingLabel(token: string): string {
	if (token.startsWith('each ')) return relationLabel(token.slice('each '.length));
	const bare = token.replace(/\(.*\)$/, '');
	return strings.prompts.variableNames[bare] ?? bare;
}

/** "a", "a and b", "a, b and c" — deduped, because two tokens can want the same fact. */
export function joinLabels(labels: readonly string[]): string {
	const unique = [...new Set(labels)];
	if (unique.length === 0) return '';
	if (unique.length === 1) return unique[0]!;
	return `${unique.slice(0, -1).join(', ')} and ${unique[unique.length - 1]!}`;
}
