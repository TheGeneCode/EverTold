import { describe, expect, it } from 'vitest';
import { buildContext, EMPTY_CONTEXT } from '#lib/prompts/facts.ts';
import { expand, fanoutRelations, isFanout, normalize, render } from '#lib/prompts/template.ts';
import { hometown, member, self } from '#lib/prompts/test-helpers.ts';

/**
 * The traps that are JavaScript's alone.
 *
 * The shared fixture (`template.conformance.test.ts`) already proves this engine agrees with the
 * Python one on the grammar. What it cannot prove is that the *translation* is safe from the
 * two ways a JavaScript port silently diverges: `$`-sequences being read as capture references
 * inside a replacement string, and `lastIndex` state surviving between calls on a `/g` regex.
 * Neither shows up in the fixture, because neither Python nor a first render exhibits it.
 */

describe('the replacement-string trap', () => {
	it('render survives a dollar sign in a fact name', () => {
		const context = buildContext([self('Marjorie', 1942), hometown("Bob's $1 Diner")]);

		const result = render('What do you remember about {hometown}?', context);

		expect(result.text).toBe("What do you remember about Bob's $1 Diner?");
		expect(result.resolved).toBe(true);
	});

	it('leaves every $-sequence the language treats specially alone', () => {
		// `$&` is the whole match, `` $` `` is everything before it, `$'` everything after, and
		// `$$` a literal dollar -- all four would corrupt a name passed as a replacement string.
		const context = buildContext([self('Marjorie', 1942), hometown("$& $` $' $$ $1")]);

		const result = render('Tell me about {hometown}.', context);

		expect(result.text).toBe("Tell me about $& $` $' $$ $1.");
	});

	it('survives a dollar sign in a fan-out member name', () => {
		const context = buildContext([
			self('Marjorie', 1942),
			member('fact-ruth', 'Ruth $1 Smith', 'sibling', 1944)
		]);

		const plan = expand('A memory of {each sibling}?', context);

		expect(plan.instances.map((instance) => instance.text)).toEqual(['A memory of Ruth $1 Smith?']);
	});
});

describe('the regex-metacharacter trap', () => {
	it('render survives regex metacharacters in a name', () => {
		const context = buildContext([self('Marjorie', 1942), hometown('Ruth (née Hall)')]);

		const result = render('Where is {hometown}?', context);

		expect(result.text).toBe('Where is Ruth (née Hall)?');
	});

	it('strips template metacharacters out of a fan-out name rather than re-templating', () => {
		const context = buildContext([
			self('Marjorie', 1942),
			member('fact-trick', '{name}[[x]]', 'sibling', 1930)
		]);

		const plan = expand('A memory of {each sibling}?', context);

		// The member's own name lands as inert text -- never re-read as `{name}`, which would
		// otherwise print the journal owner's name in place of the sibling's.
		expect(plan.instances[0]?.text).toBe('A memory of namex?');
		expect(plan.instances[0]?.text).not.toContain('Marjorie');
	});
});

describe('the lastIndex trap', () => {
	it('render is not affected by lastIndex state', () => {
		const context = buildContext([self('Marjorie', 1942), hometown('Dayton')]);
		const template = 'In {hometown}, {name} was {age_in(1972)}.';

		const first = render(template, context);
		const second = render(template, context);
		const third = render(template, context);

		expect(first.text).toBe('In Dayton, Marjorie was 30.');
		expect(second.text).toBe(first.text);
		expect(third.text).toBe(first.text);
	});

	it('reports the same relations however often it is asked', () => {
		const template = 'A memory of {each sibling}?';

		expect(fanoutRelations(template)).toEqual(['sibling']);
		expect(fanoutRelations(template)).toEqual(['sibling']);
		expect(isFanout(template)).toBe(true);
		expect(isFanout(template)).toBe(true);
	});

	it('expands the same plan twice in a row', () => {
		const context = buildContext([
			self('Marjorie', 1942),
			member('fact-alan', 'Alan', 'sibling', 1938),
			member('fact-ruth', 'Ruth', 'sibling', 1944)
		]);
		const template = 'Tell me about {each sibling} — what made {each sibling} laugh?';

		const first = expand(template, context);
		const second = expand(template, context);

		expect(first.instances.map((instance) => instance.text)).toEqual([
			'Tell me about Alan — what made Alan laugh?',
			'Tell me about Ruth — what made Ruth laugh?'
		]);
		expect(second.instances.map((instance) => instance.text)).toEqual(
			first.instances.map((instance) => instance.text)
		);
	});
});

describe('grammar rule 3: an elder never sees the machinery', () => {
	const DEGRADATIONS = [
		'Tell me about {hometown}.',
		'Tell me about {unknown_token}.',
		'Tell me about {each sibling}.',
		'What was 1972 like?[[ You were {age_in(1972)} that year.]]',
		'Unclosed [[ clause with {hometown}.',
		'A stray ]] delimiter.',
		'A nested [[a[[b]]c]] clause.',
		'[[]]'
	];
	// Text that is not a token at all -- `{name(` never closes, `{}` names nothing -- is left
	// exactly as typed by *both* engines. That is deliberate: it is the writer's own literal
	// text, not grammar the engine consumed and failed to fill in.

	it.each(DEGRADATIONS)('render never emits braces: %s', (template) => {
		const result = render(template, EMPTY_CONTEXT);

		expect(result.text).not.toMatch(/[{}]/);
		expect(result.text).not.toContain('[[');
		expect(result.text).not.toContain(']]');
	});
});

describe('ordering and degradation', () => {
	it('expand orders instances oldest-first', () => {
		const context = buildContext([
			self('Marjorie', 1942),
			member('fact-ruth', 'Ruth', 'sibling', 1944),
			member('fact-alan', 'Alan', 'sibling', 1938),
			member('fact-june', 'June', 'sibling', null)
		]);

		const plan = expand('A memory of {each sibling}?', context);

		expect(plan.instances.map((instance) => instance.factName)).toEqual(['Alan', 'Ruth', 'June']);
		expect(plan.count).toBe(3);
	});

	it('names an unresolved top-level token in missing, sorted and deduped', () => {
		const result = render('{hometown} and {hometown} and {name}.', EMPTY_CONTEXT);

		expect(result.missing).toEqual(['hometown', 'name']);
		expect(result.resolved).toBe(false);
	});

	it('refuses two collections rather than cross-producting them', () => {
		const context = buildContext([
			member('fact-alan', 'Alan', 'sibling', 1938),
			member('fact-kim', 'Kim', 'child', 1968)
		]);

		const plan = expand('{each sibling} and {each child}?', context);

		expect(plan.relation).toBeNull();
		expect(plan.missing).toEqual(['multiple_collections']);
	});

	it('reports a fan-out over an empty collection as unresolved, not as an error', () => {
		const plan = expand('A memory of {each child}?', EMPTY_CONTEXT);

		expect(plan.relation).toBe('child');
		expect(plan.count).toBe(0);
		expect(plan.resolved).toBe(false);
	});

	it('returns a null relation for a template that is not a fan-out', () => {
		const plan = expand('Just a question.', EMPTY_CONTEXT);

		expect(plan.relation).toBeNull();
		expect(plan.missing).toEqual([]);
	});

	it('records the facts that contributed, sorted', () => {
		const context = buildContext([self('Marjorie', 1942), hometown('Dayton')]);

		const result = render('{name} of {hometown}, born {birth_year}.', context);

		expect(result.usedFactIds).toEqual(['fact-hometown', 'fact-self']);
	});
});

describe('normalize', () => {
	it('collapses runs of spaces, pulls punctuation back, and trims a dangling dash', () => {
		expect(normalize('a  b')).toBe('a b');
		expect(normalize('a ,b')).toBe('a,b');
		expect(normalize('What happened —  ')).toBe('What happened');
		expect(normalize('  padded  ')).toBe('padded');
	});

	it('trims a dangling en dash as well as an em dash', () => {
		expect(normalize('What happened –  ')).toBe('What happened');
	});
});

describe('empty and whitespace-only input', () => {
	it('renders an empty template to empty, resolved text', () => {
		const result = render('', EMPTY_CONTEXT);

		expect(result.text).toBe('');
		expect(result.resolved).toBe(true);
		expect(result.missing).toEqual([]);
	});

	it('is not a fan-out and expands to the null-relation plan', () => {
		expect(isFanout('')).toBe(false);
		expect(fanoutRelations('   ')).toEqual([]);
		expect(expand('   ', EMPTY_CONTEXT).relation).toBeNull();
	});
});

describe('a relation the client does not model', () => {
	it('render never resolves a bare {each <relation>} token, modelled or not', () => {
		const result = render('Tell me about {each sibling}.', EMPTY_CONTEXT);

		expect(result.resolved).toBe(false);
		expect(result.missing).toEqual(['each sibling']);
	});

	it('expand refuses an each-relation string outside FANOUT_RELATIONS rather than crashing', () => {
		// Syntactically valid ({each <word>}), but "mentor" is not one of RELATIONS -- a wire
		// context with a relation the client does not (yet) model must degrade, not throw.
		const plan = expand('A memory of {each mentor}?', EMPTY_CONTEXT);

		expect(plan.relation).toBe('mentor');
		expect(plan.count).toBe(0);
		expect(plan.resolved).toBe(false);
		expect(plan.missing).toEqual(['mentor']);
	});
});

describe('a fan-out token wrapped in an optional clause', () => {
	it('drops the clause cleanly when the collection is empty, leaving the rest of the sentence intact', () => {
		// This is the exact shape PromptComposer's `blocked` derivation relies on: an
		// unresolvable {each ...} INSIDE a clause is never surfaced (grammar rule: an optional
		// clause failing is the designed-for outcome), so the plain render can still succeed even
		// though the template is technically a fan-out template.
		const template = 'A quiet day.[[ Tell me about {each sibling} today.]]';

		const result = render(template, EMPTY_CONTEXT);

		expect(result.text).toBe('A quiet day.');
		expect(result.resolved).toBe(true);
		expect(result.missing).toEqual([]);
	});
});

describe('a fan-out member name that strips to nothing', () => {
	it('substitutes an empty string rather than crashing or leaving the raw name', () => {
		const context = buildContext([
			self('Marjorie', 1942),
			// Every character here is a template metacharacter, so nameMetacharPattern removes
			// the whole name.
			member('fact-blank', '[[]]', 'sibling', 1930)
		]);

		const plan = expand('A memory of {each sibling}?', context);

		expect(plan.instances).toHaveLength(1);
		expect(plan.instances[0]?.text).toBe('A memory of?');
		expect(plan.instances[0]?.factName).toBe('[[]]');
	});
});
