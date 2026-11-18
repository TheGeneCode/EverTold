/**
 * The deterministic prompt template engine. Pure string in, pure string out.
 *
 * **Counterpart: `backend/src/evertold/prompts/template.py`.** A literal translation — same
 * function names, same argument order, same return shapes — so the two files can be read side
 * by side. `shared/template-cases.json` is the contract that keeps them honest: both stacks
 * execute every case in it (`template.conformance.test.ts` here,
 * `backend/tests/test_template_conformance.py` there). Do not "fix" one engine to match the
 * other — edit the fixture, then make both pass.
 *
 * There is no LLM here and there never will be (docs/ARCHITECTURE.md §Prompts pipeline). The
 * whole grammar is:
 *
 *     {name} {birth_year} {hometown} {spouse}      scalar facts
 *     {age_in(1972)} {year_when_age(30)}           year arithmetic
 *     {era}                                        the caller-supplied age band as prose
 *     {each sibling}                               fan-out marker
 *     [[ … ]]                                      optional clause
 *
 * `[[…]]` is what makes "missing facts degrade gracefully" expressible. A clause is emitted
 * only when every token inside it resolves; otherwise the clause is removed whole and the
 * whitespace it leaves behind is repaired. A token *outside* a clause that cannot resolve is a
 * different situation: the sentence was authored around it, so removing it leaves nonsense.
 * Those renders come back `resolved: false` with the token named in `missing`, and the caller
 * must not queue them.
 *
 * ## Three JavaScript traps this translation avoids
 *
 * 1. **`String.prototype.replace` reads `$&`, `$1`, `` $` `` in a *replacement string* as
 *    capture references.** A hometown named `"Bob's $1 Diner"` would otherwise expand into
 *    whatever group 1 matched. Every substitution below therefore goes through a replacer
 *    **function** (whose return value is inserted verbatim) or through `spliceMatches`, which
 *    concatenates slices by hand.
 * 2. **A `RegExp` with `/g` carries `lastIndex` between calls.** Every pattern here is built
 *    fresh per call by a small factory, so no render can be affected by the one before it.
 * 3. **Python's `re.DOTALL` is JavaScript's `s` flag, and Python's `\Z` is JavaScript's `$`
 *    with no `m` flag.** Both are spelled out at their patterns.
 */

import { formatEra, ageIn, yearWhenAge, type Era } from '#lib/prompts/agemath.ts';
import { collectionOf, RELATIONS, type FactContext, type FactRef } from '#lib/prompts/facts.ts';

// One pattern for both token shapes so a single pass can tell them apart. `each` is matched
// before the plain-name alternative, otherwise `{each sibling}` would fail to match at all
// (the space is not in `[a-z_]`). Named groups so this reads identically to the Python source.
const TOKEN_SOURCE =
	'\\{\\s*(?:each\\s+(?<relation>[a-z_]+)' +
	'|(?<name>[a-z_]+)(?:\\(\\s*(?<arg>-?\\d+)\\s*\\))?)\\s*\\}';

// Non-greedy and `s` (Python's `re.DOTALL`): clauses never nest. A malformed template (an
// unclosed `[[`, a lone `]]`, or a nested `[[a[[b]]c]]`) leaves stray delimiters this cannot
// pair; `render` scrubs those (see `strayDelimiterPattern`) so grammar rule 3 holds even on
// adversarial input.
const CLAUSE_SOURCE = '\\[\\[(.*?)\\]\\]';

// Trap 2: a factory per pattern, never a shared `/g` instance. `lastIndex` cannot leak from
// one render into the next if no two calls share an object.
const tokenPattern = (): RegExp => new RegExp(TOKEN_SOURCE, 'g');
const clausePattern = (): RegExp => new RegExp(CLAUSE_SOURCE, 'gs');
/** Any clause delimiter left unpaired after the clause pass ran. */
const strayDelimiterPattern = (): RegExp => /\[\[|\]\]/g;

// Space left in front of punctuation by a dropped clause, and runs of spaces.
const multiSpacePattern = (): RegExp => /[ \t]{2,}/g;
const spaceBeforePunctPattern = (): RegExp => /\s+([,.;:!?])/g;
// `$` with no `m` flag is Python's `\Z`: the absolute end of the string.
const spaceBeforeDashPattern = (): RegExp => /\s+(—|–)\s+$/;

// A member's name is spliced into the template and then re-rendered, so any template
// metacharacter it carries would be reinterpreted as grammar instead of printed: a sibling
// named "{name}" would otherwise render as the journal owner's own name, and one carrying
// "[["/"]]" could repaint a real `[[…]]` clause boundary and splice unrelated text together.
const nameMetacharPattern = (): RegExp => /[{}[\]]/g;

export const SCALAR_NAMES: ReadonlySet<string> = new Set([
	'name',
	'birth_year',
	'hometown',
	'spouse',
	'era'
]);
export const FUNCTION_NAMES: ReadonlySet<string> = new Set(['age_in', 'year_when_age']);

/**
 * Every collection a template may fan out over. `other` is deliberately included: a Steward who
 * filed "the neighbours" under `other` should still be able to ask about each of them.
 */
export const FANOUT_RELATIONS: ReadonlySet<string> = new Set<string>(RELATIONS);

/**
 * One rendered prompt, plus everything the caller needs to decide what to do with it.
 *
 * `text` is always populated — the composer's live preview shows it even when degraded — but
 * only a `resolved: true` result may be queued onto a pile.
 *
 * `missing` and `usedFactIds` are sorted, deduped arrays. JavaScript has no `frozenset`, and an
 * unordered `Set` would make the conformance assertions order-dependent on insertion; sorting
 * is the deterministic stand-in for Python's `frozenset` / `tuple(sorted(...))`.
 */
export interface RenderResult {
	readonly text: string;
	readonly resolved: boolean;
	readonly missing: readonly string[];
	/** `life_fact.id`s that contributed, frozen onto the prompt at queue time as provenance. */
	readonly usedFactIds: readonly string[];
}

/** One concrete question a fan-out will queue, and the fact it came from. */
export interface FanoutInstance {
	readonly factId: string;
	readonly factName: string;
	readonly text: string;
	readonly usedFactIds: readonly string[];
}

/**
 * What composing a template over a collection *would* do, before anything is queued.
 *
 * `relation === null` means this is not a fan-out template at all — the caller should fall back
 * to a plain `render()`. An empty `instances` with `relation` set means the template is a
 * fan-out but the journal has nobody in that collection yet, which is a thing to say kindly
 * rather than an error.
 */
export interface FanoutPlan {
	readonly relation: string | null;
	readonly instances: readonly FanoutInstance[];
	readonly resolved: boolean;
	readonly missing: readonly string[];
	readonly count: number;
}

/** One matched token, flattened out of the `RegExpExecArray` its named groups live on. */
interface Token {
	readonly relation: string | null;
	readonly name: string | null;
	readonly arg: string | null;
}

function toToken(match: RegExpExecArray | RegExpMatchArray): Token {
	const groups = match.groups ?? {};
	return {
		relation: groups['relation'] ?? null,
		name: groups['name'] ?? null,
		arg: groups['arg'] ?? null
	};
}

/**
 * Replace every match of `pattern` with `replacer`'s return value, verbatim.
 *
 * Trap 1 made structural: the pieces are concatenated by hand, so there is no replacement
 * string for the engine to scan for `$&`/`$1`. Trap 2 too — `pattern` is a fresh object per
 * call, and `matchAll` never mutates the caller's `lastIndex`.
 */
function spliceMatches(
	text: string,
	pattern: RegExp,
	replacer: (match: RegExpMatchArray) => string
): string {
	let out = '';
	let cursor = 0;
	for (const match of text.matchAll(pattern)) {
		const index = match.index ?? 0;
		out += text.slice(cursor, index) + replacer(match);
		cursor = index + match[0].length;
	}
	return out + text.slice(cursor);
}

/**
 * One token -> `[text, usedFactId]`. `text === null` means unresolved.
 *
 * A `{each …}` token is never resolvable here; `expand` handles it, and a caller that renders a
 * fan-out template directly gets `missing: ["each <relation>"]` rather than a silent drop.
 */
function resolveToken(
	token: Token,
	context: FactContext,
	era: Era | null
): [string | null, string | null] {
	if (token.relation !== null) return [null, null];

	const { name, arg } = token;

	if (name === 'name') return [context.name, context.self_fact_id];
	if (name === 'hometown') return [context.hometown, context.hometown_fact_id];
	if (name === 'spouse') return [context.spouse, context.spouse_fact_id];
	if (name === 'birth_year') {
		const year = context.birth_year;
		return year !== null ? [String(year), context.self_fact_id] : [null, null];
	}
	if (name === 'era') {
		return era !== null ? [formatEra(era), context.self_fact_id] : [null, null];
	}
	if (name !== null && FUNCTION_NAMES.has(name)) {
		if (arg === null || context.birth_year === null) return [null, null];
		const argument = Number.parseInt(arg, 10);
		const computed =
			name === 'age_in'
				? ageIn(context.birth_year, argument)
				: yearWhenAge(context.birth_year, argument);
		return computed !== null ? [String(computed), context.self_fact_id] : [null, null];
	}
	return [null, null];
}

/** How an unresolved token names itself in `missing` — the whole token, minus braces. */
function tokenLabel(token: Token): string {
	if (token.relation !== null) return `each ${token.relation}`;
	const name = token.name ?? '';
	return token.arg === null ? name : `${name}(${token.arg})`;
}

interface Substitution {
	readonly text: string;
	readonly missing: Set<string>;
	readonly used: Set<string>;
}

/**
 * Replace every token in `text`.
 *
 * Unresolved tokens are removed from the text (never left as raw braces an elder could see)
 * but reported, so the caller decides whether the result is usable.
 */
function substitute(text: string, context: FactContext, era: Era | null): Substitution {
	const missing = new Set<string>();
	const used = new Set<string>();

	const replaced = spliceMatches(text, tokenPattern(), (match) => {
		const token = toToken(match);
		const [value, factId] = resolveToken(token, context, era);
		if (value === null) {
			missing.add(tokenLabel(token));
			return '';
		}
		if (factId !== null) used.add(factId);
		return value;
	});

	return { text: replaced, missing, used };
}

/**
 * Repair the whitespace a dropped clause or token leaves behind.
 *
 * Runs last and once. Order matters, and is the same as Python's: collapse runs of spaces
 * first, then pull punctuation back against the word before it, then trim a sentence that now
 * ends on a dangling dash.
 */
export function normalize(text: string): string {
	let cleaned = text.replace(multiSpacePattern(), () => ' ');
	cleaned = cleaned.replace(
		spaceBeforePunctPattern(),
		(_match, punctuation: string) => punctuation
	);
	cleaned = cleaned.replace(spaceBeforeDashPattern(), () => '');
	return cleaned.trim();
}

/**
 * Render a template against one journal's facts.
 *
 * Clauses are resolved first — exactly as in Python — so a dropped one takes its whole span
 * with it; only then are top-level tokens substituted. `era` is supplied by the caller because
 * it is a property of the *prompt*, not of the journal.
 */
export function render(
	templateText: string,
	context: FactContext,
	era: Era | null = null
): RenderResult {
	const missing = new Set<string>();
	const used = new Set<string>();

	const withClauses = spliceMatches(templateText, clausePattern(), (match) => {
		const clause = substitute(match[1] ?? '', context, era);
		// Dropped whole. Its unmet tokens are NOT reported: an optional clause failing is the
		// designed-for outcome, not a defect in the render.
		if (clause.missing.size > 0) return '';
		for (const id of clause.used) used.add(id);
		return clause.text;
	});

	// Scrub any unpaired `[[`/`]]` a malformed template left behind (rule 3): never surface a
	// raw clause delimiter to an elder. A no-op on well-formed templates, which leave none.
	const scrubbed = withClauses.replace(strayDelimiterPattern(), () => '');

	const top = substitute(scrubbed, context, era);
	for (const label of top.missing) missing.add(label);
	for (const id of top.used) used.add(id);

	return {
		text: normalize(top.text),
		resolved: missing.size === 0,
		missing: [...missing].sort(),
		usedFactIds: [...used].sort()
	};
}

/** Every distinct `{each …}` relation named in a template, sorted. */
export function fanoutRelations(templateText: string): readonly string[] {
	const found = new Set<string>();
	for (const match of templateText.matchAll(tokenPattern())) {
		const relation = match.groups?.['relation'];
		if (relation !== undefined) found.add(relation);
	}
	return [...found].sort();
}

/** Whether this template queues one question per collection member. */
export function isFanout(templateText: string): boolean {
	return fanoutRelations(templateText).length > 0;
}

function unresolvedPlan(relation: string | null, missing: readonly string[]): FanoutPlan {
	return { relation, instances: [], resolved: false, missing, count: 0 };
}

/**
 * Plan the concrete questions a fan-out template produces. Queues nothing.
 *
 * Every `{each X}` occurrence in one instance renders as that member's name, so "Tell me about
 * {each sibling} — what made {each sibling} laugh?" reads correctly. All other tokens resolve
 * against the journal context exactly as in `render`, which is why per-instance sub-variables
 * (a sibling's *own* birth year) are out of scope for v1: the instance contributes a name, not
 * a nested context.
 */
export function expand(
	templateText: string,
	context: FactContext,
	era: Era | null = null
): FanoutPlan {
	const relations = fanoutRelations(templateText);
	if (relations.length === 0) return unresolvedPlan(null, []);
	if (relations.length > 1) {
		// Refused, not cross-producted. There is no honest preview for n×m questions.
		return unresolvedPlan(null, ['multiple_collections']);
	}

	const relation = relations[0]!;
	if (!FANOUT_RELATIONS.has(relation)) return unresolvedPlan(relation, [relation]);

	const members: readonly FactRef[] = collectionOf(context, relation);
	if (members.length === 0) return unresolvedPlan(relation, [relation]);

	const instances: FanoutInstance[] = [];
	const missing = new Set<string>();

	for (const member of members) {
		// Substituting the name *before* rendering keeps one engine: from here on the text is an
		// ordinary scalar template, so clause dropping and normalisation are identical to a
		// non-fan-out prompt. The name is stripped of template metacharacters first so it is
		// inert data, never re-interpreted grammar.
		const safeName = member.name.replace(nameMetacharPattern(), () => '');
		const bound = spliceMatches(templateText, tokenPattern(), (match) =>
			match.groups?.['relation'] === relation ? safeName : match[0]
		);
		const rendered = render(bound, context, era);
		for (const label of rendered.missing) missing.add(label);
		instances.push({
			factId: member.id,
			factName: member.name,
			text: rendered.text,
			usedFactIds: [...new Set([member.id, ...rendered.usedFactIds])].sort()
		});
	}

	return {
		relation,
		instances,
		resolved: missing.size === 0,
		missing: [...missing].sort(),
		count: instances.length
	};
}
