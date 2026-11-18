import { describe, expect, it } from 'vitest';
import { answerAudienceFor, OPEN } from '#lib/journaler/answerAudience.ts';
import { makePrompt } from '#lib/sync/test-helpers.ts';
import { strings } from '#lib/strings.ts';

describe('answerAudienceFor', () => {
	it('narrows for a private question from somebody else', () => {
		const audience = answerAudienceFor(
			makePrompt({ visibility: 'private', author_person_id: 'p2', author_display_name: 'Ruth' }),
			'p1'
		);

		expect(audience.visibility).toBe('custom');
		expect(audience.notice).toContain('Ruth');
		expect(audience.sharePersonId).toBe('p2');
	});

	it('is open for a public question', () => {
		const audience = answerAudienceFor(
			makePrompt({ visibility: 'public', author_person_id: 'p2', author_display_name: 'Ruth' }),
			'p1'
		);

		expect(audience).toEqual(OPEN);
	});

	it('is open when the asker is the journaler', () => {
		const audience = answerAudienceFor(
			makePrompt({ visibility: 'private', author_person_id: 'p1', author_display_name: 'Mary' }),
			'p1'
		);

		expect(audience).toEqual(OPEN);
	});

	it('is open when no prompt is being answered', () => {
		expect(answerAudienceFor(null, 'p1')).toEqual(OPEN);
	});

	it('is open when the asker is a Steward, not a family member', () => {
		// A Steward's compose_custom question is administrative, and a Steward typically holds
		// no Grant on the journal -- narrowing to them would leave the answer readable by
		// nobody but the Journaler.
		const audience = answerAudienceFor(
			makePrompt({
				visibility: 'private',
				author_person_id: 'steward-1',
				author_display_name: 'Sam',
				author_is_steward: true
			}),
			'p1'
		);

		expect(audience).toEqual(OPEN);
	});

	it('falls back when no name reached us', () => {
		const audience = answerAudienceFor(
			makePrompt({ visibility: 'private', author_person_id: 'p2', author_display_name: null }),
			'p1'
		);

		expect(audience.notice).toContain(strings.publish.answerPrivateSomebody);
		expect(audience.notice).not.toContain('null');
	});
});
