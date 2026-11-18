import { describe, expect, it } from 'vitest';
import type { MirrorPrompt } from '#lib/sync/db.ts';
import { makePrompt } from '#lib/sync/test-helpers.ts';
import { familyQuestion, familyQuestions } from '#lib/viewer/publicQuestions.ts';
import { strings } from '#lib/strings.ts';

/**
 * `answered` is read from the prompt's own state, never from an entry lookup — this list must
 * never claim an entry exists that the reader cannot open (see `publicQuestions.ts`).
 */

function prompt(overrides: Partial<MirrorPrompt> = {}): MirrorPrompt {
	return {
		...makePrompt({
			id: 'prompt-1',
			journal_id: 'j-mary',
			source: 'custom',
			visibility: 'public',
			author_person_id: 'ruth',
			author_display_name: 'Ruth'
		}),
		is_deleted: 0,
		...overrides
	};
}

describe('familyQuestion', () => {
	it('says waiting for a pile question', () => {
		const question = familyQuestion(prompt({ state: 'pile' }), 'Mary');

		expect(question.status).toBe(strings.viewer.familyQuestionWaiting);
		expect(question.answered).toBe(false);
	});

	it('says answered without a link', () => {
		const question = familyQuestion(prompt({ state: 'answered' }), 'Mary');

		expect(question.status).toContain('Mary');
		expect(question.status).toBe(strings.viewer.familyQuestionAnswered('Mary'));
		expect(question.answered).toBe(true);
		expect('entryId' in question).toBe(false);
	});

	it('falls back when no name reached us', () => {
		const question = familyQuestion(prompt({ author_display_name: null }), 'Mary');

		expect(question.askerName).toBeNull();
	});

	it('carries the rendered text and id through unchanged', () => {
		const question = familyQuestion(
			prompt({ id: 'p-9', rendered_text: 'What was the wedding like?' }),
			'Mary'
		);

		expect(question.id).toBe('p-9');
		expect(question.text).toBe('What was the wedding like?');
	});

	it('does not treat an offered or snoozed prompt as answered', () => {
		// `answered` is a strict `state === 'answered'` check — any other pile-adjacent state
		// (offered, snoozed) must fall on the "waiting" side, not silently pass through as
		// something else. Neither is reachable for a public follow-up today, but the function
		// takes any `MirrorPrompt`, and a strict equality check is exactly the kind of thing an
		// enum-widening change breaks silently elsewhere in this project.
		expect(familyQuestion(prompt({ state: 'offered' }), 'Mary').answered).toBe(false);
		expect(familyQuestion(prompt({ state: 'snoozed' }), 'Mary').answered).toBe(false);
	});

	it('renders an empty journalerName rather than crashing', () => {
		// Handoff risk area #4: a null/empty journalerName reaching this module (e.g. the page
		// calls it before the journal name has loaded) is only tested here, at the pure-module
		// level, per the handoff's own note. No guard exists for it — the empty string is spliced
		// straight into the template, so the copy degrades (" has answered this") rather than
		// throwing. Pinned as current behaviour.
		const question = familyQuestion(prompt({ state: 'answered' }), '');

		expect(question.status).toBe(strings.viewer.familyQuestionAnswered(''));
		expect(() => familyQuestion(prompt({ state: 'answered' }), '')).not.toThrow();
	});
});

describe('familyQuestions', () => {
	it('maps each prompt through familyQuestion, keeping order', () => {
		const questions = familyQuestions(
			[prompt({ id: 'p-1', state: 'pile' }), prompt({ id: 'p-2', state: 'answered' })],
			'Mary'
		);

		expect(questions.map((question) => question.id)).toEqual(['p-1', 'p-2']);
		expect(questions[0].answered).toBe(false);
		expect(questions[1].answered).toBe(true);
	});

	it('an empty list yields an empty result', () => {
		expect(familyQuestions([], 'Mary')).toEqual([]);
	});
});
