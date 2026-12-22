import type { Attachment } from '#lib/api/attachments.ts';
import type { Entry } from '#lib/api/entries.ts';
import type { LifeFact } from '#lib/api/facts.ts';
import type { Journal } from '#lib/api/journals.ts';
import type { Prompt } from '#lib/api/prompts.ts';
import type { Reaction } from '#lib/api/reactions.ts';
import { EvertoldDb } from '#lib/sync/db.ts';

/**
 * Shared fixtures for the sync specs.
 *
 * Vitest runs spec files in parallel against one in-memory IndexedDB, so every test needs
 * its own database name — a shared `evertold` handle would let one spec's `clear()` erase
 * another's rows mid-assertion.
 */

let dbCounter = 0;

/** A database no other test can reach. Delete it in `afterEach`. */
export function freshDb(): EvertoldDb {
	dbCounter += 1;
	return new EvertoldDb(`test-${Date.now()}-${dbCounter}`);
}

/** A wire-shaped entry with sane defaults; override only what the assertion cares about. */
export function makeEntry(overrides: Partial<Entry> = {}): Entry {
	return {
		id: 'entry-1',
		journal_id: 'journal-1',
		title: null,
		body: 'A memory.',
		status: 'draft',
		visibility: 'standing',
		occurred_precision: 'unknown',
		occurred_start: null,
		occurred_end: null,
		era_label: null,
		answered_prompt_id: null,
		answered_prompt_text: null,
		conflict_of_entry_id: null,
		attachments: [],
		created_at: '2026-01-01T00:00:00Z',
		updated_at: '2026-01-01T00:00:00Z',
		deleted_at: null,
		rev: 1,
		...overrides
	};
}

/** A wire-shaped attachment with sane defaults; override only what the assertion cares about. */
export function makeAttachment(overrides: Partial<Attachment> = {}): Attachment {
	return {
		id: 'attachment-1',
		entry_id: 'entry-1',
		kind: 'photo',
		mime: 'image/jpeg',
		sha256: 'a'.repeat(64),
		size_bytes: 1024,
		original_filename: 'photo.jpg',
		caption: null,
		position: 0,
		width: null,
		height: null,
		duration_ms: null,
		transcript: null,
		transcript_status: 'none',
		transcript_source: null,
		created_at: '2026-01-01T00:00:00Z',
		updated_at: '2026-01-01T00:00:00Z',
		...overrides
	};
}

/** A wire-shaped life fact with sane defaults; override only what the assertion cares about. */
export function makeFact(overrides: Partial<LifeFact> = {}): LifeFact {
	return {
		id: 'fact-1',
		journal_id: 'journal-1',
		kind: 'person',
		role: null,
		relation: null,
		name: 'Ruth',
		birth_year: null,
		death_year: null,
		start_year: null,
		end_year: null,
		details: {},
		status: 'confirmed',
		suggested_by_person_id: null,
		created_at: '2026-01-01T00:00:00Z',
		updated_at: '2026-01-01T00:00:00Z',
		deleted_at: null,
		rev: 1,
		...overrides
	};
}

/** A wire-shaped reaction with sane defaults; override only what the assertion cares about. */
export function makeReaction(overrides: Partial<Reaction> = {}): Reaction {
	return {
		id: 'reaction-1',
		entry_id: 'entry-1',
		person_id: 'person-1',
		person_display_name: 'Mary',
		emoji: '❤️',
		label: 'a heart',
		rev: 1,
		created_at: '2026-01-01T00:00:00Z',
		updated_at: '2026-01-01T00:00:00Z',
		deleted_at: null,
		...overrides
	};
}

/** A wire-shaped journal with sane defaults; override only what the assertion cares about. */
export function makeJournal(overrides: Partial<Journal> = {}): Journal {
	return {
		id: 'journal-1',
		journaler_person_id: 'person-1',
		title: "Mary's journal",
		journaler_display_name: 'Mary',
		default_audience_id: null,
		cadence: 'off',
		cadence_n: null,
		timezone: 'Europe/London',
		created_at: '2026-01-01T00:00:00Z',
		...overrides
	};
}

/** A wire-shaped prompt with sane defaults; override only what the assertion cares about. */
export function makePrompt(overrides: Partial<Prompt> = {}): Prompt {
	return {
		id: 'prompt-1',
		journal_id: 'journal-1',
		source: 'reservoir',
		template_text: 'What did you do today?',
		rendered_text: 'What did you do today?',
		category: null,
		author_person_id: null,
		author_display_name: null,
		author_is_steward: false,
		state: 'pile',
		// The server column default, and the value every existing caller expects — only a
		// Viewer's own ask (askQuestion) defaults to 'public'.
		visibility: 'private',
		snooze_until: null,
		offered_at: null,
		position: 0,
		about_entry_id: null,
		reservoir_prompt_id: null,
		parent_prompt_id: null,
		source_fact_id: null,
		telling_group_id: null,
		also_asked_names: null,
		render_context: {},
		created_at: '2026-01-01T00:00:00Z',
		updated_at: '2026-01-01T00:00:00Z',
		deleted_at: null,
		rev: 1,
		...overrides
	};
}
