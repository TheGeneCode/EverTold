import { describe, expect, it } from 'vitest';
import {
	promptAlsoAskedNote,
	promptAttribution,
	promptPrivacyNote,
	promptSourceLabel,
	promptStatusNote
} from '#lib/journaler/promptDisplay.ts';
import { makePrompt } from '#lib/sync/test-helpers.ts';
import { strings } from '#lib/strings.ts';

describe('promptSourceLabel', () => {
	it('names the library for a reservoir question', () => {
		expect(promptSourceLabel(makePrompt({ source: 'reservoir' }))).toBe(
			strings.prompts.fromLibrary
		);
	});

	it('credits the family for a question someone wrote', () => {
		expect(promptSourceLabel(makePrompt({ source: 'custom' }))).toBe(strings.prompts.fromFamily);
	});

	it('credits the family for a follow-up too — a follow-up is a person asking', () => {
		expect(promptSourceLabel(makePrompt({ source: 'followup' }))).toBe(strings.prompts.fromFamily);
	});
});

describe('promptAlsoAskedNote', () => {
	it('is null when nobody else was asked', () => {
		expect(promptAlsoAskedNote(makePrompt())).toBeNull();
		expect(promptAlsoAskedNote(makePrompt({ also_asked_names: null }))).toBeNull();
		expect(promptAlsoAskedNote(makePrompt({ also_asked_names: [] }))).toBeNull();
	});

	it('names one or several others', () => {
		expect(promptAlsoAskedNote(makePrompt({ also_asked_names: ['Grandpa'] }))).toBe(
			'Grandpa was asked this too.'
		);
		expect(promptAlsoAskedNote(makePrompt({ also_asked_names: ['Grandpa', 'Ruth', 'Sam'] }))).toBe(
			'Grandpa, Ruth and Sam were asked this too.'
		);
	});
});

describe('promptAttribution', () => {
	it('names the asker', () => {
		expect(promptAttribution(makePrompt({ author_display_name: 'Ruth' }))).toBe(
			strings.prompts.fromPerson('Ruth')
		);
	});

	it('is null without a name, so the caller falls back to promptSourceLabel', () => {
		expect(promptAttribution(makePrompt({ author_display_name: null }))).toBeNull();
	});
});

describe('promptStatusNote', () => {
	it('says why a snoozed question is still in the list', () => {
		expect(promptStatusNote(makePrompt({ state: 'snoozed' }))).toBe(
			strings.prompts.savedForLaterNote
		);
	});

	it('adds nothing to an ordinary waiting question', () => {
		expect(promptStatusNote(makePrompt({ state: 'pile' }))).toBeNull();
	});
});

describe('promptPrivacyNote', () => {
	it('names the asker for a privately-asked question', () => {
		expect(
			promptPrivacyNote(makePrompt({ visibility: 'private', author_display_name: 'Ruth' }))
		).toBe(strings.prompts.askedPrivately('Ruth'));
	});

	it('is null for a public question', () => {
		expect(
			promptPrivacyNote(makePrompt({ visibility: 'public', author_display_name: 'Ruth' }))
		).toBeNull();
	});

	it('is null for a private question with no second party (a reservoir draw or the writer’s own question)', () => {
		expect(
			promptPrivacyNote(makePrompt({ visibility: 'private', author_display_name: null }))
		).toBeNull();
	});
});
