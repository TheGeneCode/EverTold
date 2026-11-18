import { describe, expect, it } from 'vitest';
import { waitingQuestionCount } from '#lib/journaler/questionsBadge.ts';
import type { Prompt } from '#lib/api/prompts.ts';
import { toMirrorPrompt, type MirrorPrompt } from '#lib/sync/db.ts';
import { makePrompt } from '#lib/sync/test-helpers.ts';

/** A mirrored fixture — `makePrompt`'s wire shape plus the derived `is_deleted` column. */
function makeMirrorPrompt(overrides: Partial<Prompt> = {}): MirrorPrompt {
	return toMirrorPrompt(makePrompt(overrides));
}

describe('waitingQuestionCount', () => {
	it('counts a family question in the pile', () => {
		expect(
			waitingQuestionCount([makeMirrorPrompt({ author_person_id: 'ruth', state: 'pile' })], 'mary')
		).toBe(1);
	});

	it('counts a snoozed family question — the elder pushed it back, they did not deal with it', () => {
		expect(
			waitingQuestionCount(
				[makeMirrorPrompt({ author_person_id: 'ruth', state: 'snoozed' })],
				'mary'
			)
		).toBe(1);
	});

	it('counts the offered one when it came from family', () => {
		expect(
			waitingQuestionCount(
				[makeMirrorPrompt({ author_person_id: 'ruth', state: 'offered' })],
				'mary'
			)
		).toBe(1);
	});

	it("does not count the writer's own question", () => {
		expect(
			waitingQuestionCount([makeMirrorPrompt({ author_person_id: 'mary', state: 'pile' })], 'mary')
		).toBe(0);
	});

	it('does not count a reservoir draw', () => {
		expect(
			waitingQuestionCount([makeMirrorPrompt({ author_person_id: null, state: 'pile' })], 'mary')
		).toBe(0);
	});

	it('does not count a fan-out child', () => {
		expect(
			waitingQuestionCount(
				[makeMirrorPrompt({ author_person_id: 'ruth', state: 'pile', parent_prompt_id: 'tmpl' })],
				'mary'
			)
		).toBe(0);
	});

	it('does not count an answered question', () => {
		expect(
			waitingQuestionCount(
				[makeMirrorPrompt({ author_person_id: 'ruth', state: 'answered' })],
				'mary'
			)
		).toBe(0);
	});

	it('does not count a skipped question', () => {
		expect(
			waitingQuestionCount(
				[makeMirrorPrompt({ author_person_id: 'ruth', state: 'skipped' })],
				'mary'
			)
		).toBe(0);
	});

	it('does not count a template row', () => {
		expect(
			waitingQuestionCount(
				[makeMirrorPrompt({ author_person_id: 'ruth', state: 'template' })],
				'mary'
			)
		).toBe(0);
	});

	it('does not count a retired question', () => {
		expect(
			waitingQuestionCount(
				[
					makeMirrorPrompt({
						author_person_id: 'ruth',
						state: 'pile',
						deleted_at: '2026-02-01T00:00:00Z'
					})
				],
				'mary'
			)
		).toBe(0);
	});

	it('counts several, across pile, snoozed, and offered', () => {
		expect(
			waitingQuestionCount(
				[
					makeMirrorPrompt({ id: 'p1', author_person_id: 'ruth', state: 'pile' }),
					makeMirrorPrompt({ id: 'p2', author_person_id: 'ruth', state: 'snoozed' }),
					makeMirrorPrompt({ id: 'p3', author_person_id: 'ruth', state: 'offered' })
				],
				'mary'
			)
		).toBe(3);
	});

	it('treats a null ownPersonId as "not me" — a session with no cached person id must over-count rather than hide a waiting question', () => {
		expect(
			waitingQuestionCount([makeMirrorPrompt({ author_person_id: 'ruth', state: 'pile' })], null)
		).toBe(1);
	});

	it('returns zero for an empty mirror', () => {
		expect(waitingQuestionCount([], 'mary')).toBe(0);
	});

	it('excludes the writer\'s own question even when it is the one currently offered — the "not me" and "offered counts" clauses combine, not override each other', () => {
		expect(
			waitingQuestionCount(
				[makeMirrorPrompt({ author_person_id: 'mary', state: 'offered' })],
				'mary'
			)
		).toBe(0);
	});

	it('excludes a snoozed fan-out child — the fan-out guard applies regardless of which countable state the child is in', () => {
		expect(
			waitingQuestionCount(
				[
					makeMirrorPrompt({
						author_person_id: 'ruth',
						state: 'snoozed',
						parent_prompt_id: 'tmpl'
					})
				],
				'mary'
			)
		).toBe(0);
	});
});
