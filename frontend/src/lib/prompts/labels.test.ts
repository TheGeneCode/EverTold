import { describe, expect, it } from 'vitest';
import { joinLabels, missingLabel, relationLabel } from '#lib/prompts/labels.ts';
import { strings } from '#lib/strings.ts';

/**
 * `labels.ts` had no dedicated spec file even though the composer and `VariableHelper` both
 * depend on it to keep the engine's vocabulary (`hometown`, `each sibling`, `age_in(1972)`) off
 * an elder's screen. These are the boundary cases on the three pure functions themselves, ahead
 * of the component tests that only exercise them indirectly through rendered copy.
 */

describe('relationLabel', () => {
	it('translates a modelled relation into its plain-language name', () => {
		expect(relationLabel('sibling')).toBe(strings.prompts.relationLabels['sibling']);
		expect(relationLabel('child')).toBe(strings.prompts.relationLabels['child']);
	});

	it('falls back to the raw relation for one the copy table does not name', () => {
		expect(relationLabel('mentor')).toBe('mentor');
	});

	it('falls back verbatim for the empty string', () => {
		expect(relationLabel('')).toBe('');
	});
});

describe('missingLabel', () => {
	it('translates a bare scalar token', () => {
		expect(missingLabel('hometown')).toBe(strings.prompts.variableNames['hometown']);
	});

	it('strips the argument off a function-call token before looking it up', () => {
		expect(missingLabel('age_in(1972)')).toBe(strings.prompts.variableNames['age_in']);
		expect(missingLabel('year_when_age(30)')).toBe(strings.prompts.variableNames['year_when_age']);
	});

	it('routes an "each <relation>" marker through relationLabel', () => {
		expect(missingLabel('each sibling')).toBe(strings.prompts.relationLabels['sibling']);
		expect(missingLabel('each mentor')).toBe('mentor');
	});

	it('falls back to the bare name for a scalar the copy table does not know', () => {
		expect(missingLabel('unknown_token')).toBe('unknown_token');
	});

	it('falls back to the bare name (args stripped) for an unmodelled function call', () => {
		expect(missingLabel('mystery_fn(7)')).toBe('mystery_fn');
	});

	it('handles "each " as the entire token, naming an empty relation', () => {
		expect(missingLabel('each ')).toBe('');
	});
});

describe('joinLabels', () => {
	it('returns the empty string for no labels', () => {
		expect(joinLabels([])).toBe('');
	});

	it('returns a single label unchanged', () => {
		expect(joinLabels(['hometown'])).toBe('hometown');
	});

	it('joins two labels with "and", no comma', () => {
		expect(joinLabels(['a', 'b'])).toBe('a and b');
	});

	it('joins three or more labels with commas and a final "and"', () => {
		expect(joinLabels(['a', 'b', 'c'])).toBe('a, b and c');
		expect(joinLabels(['a', 'b', 'c', 'd'])).toBe('a, b, c and d');
	});

	it('dedupes repeated labels, keeping first-seen order', () => {
		expect(joinLabels(['a', 'b', 'a'])).toBe('a and b');
		expect(joinLabels(['x', 'x', 'x'])).toBe('x');
	});
});
