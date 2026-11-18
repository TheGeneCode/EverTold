import { describe, expect, it } from 'vitest';
import { pickResumableDraft } from '#lib/journaler/resumeDraft.ts';
import type { MirrorEntry } from '#lib/sync/db.ts';
import { makeEntry } from '#lib/sync/test-helpers.ts';

function mirror(overrides: Parameters<typeof makeEntry>[0] = {}): MirrorEntry {
	return { ...makeEntry(overrides), is_deleted: 0 as const, is_conflict: 0 as const };
}

describe('pickResumableDraft', () => {
	it('returns the most recently worked-on draft, not the most recently created one', () => {
		const a = mirror({
			id: 'a',
			created_at: '2026-01-01T00:00:00Z',
			updated_at: '2026-03-01T00:00:00Z'
		});
		const b = mirror({
			id: 'b',
			created_at: '2026-02-01T00:00:00Z',
			updated_at: '2026-02-02T00:00:00Z'
		});

		expect(pickResumableDraft([a, b])).toBe(a);
	});

	it('ignores published stories', () => {
		const published = mirror({ id: 'p', status: 'published', body: 'Done and shared.' });

		expect(pickResumableDraft([published])).toBeNull();
	});

	it('ignores an emptied draft', () => {
		const emptied = mirror({ id: 'e', status: 'draft', body: '   ', title: null });

		expect(pickResumableDraft([emptied])).toBeNull();
	});

	it('keeps a titled draft with an empty body', () => {
		const titled = mirror({ id: 't', status: 'draft', body: '', title: 'The orchard' });

		expect(pickResumableDraft([titled])).toBe(titled);
	});

	it('returns null for an empty list', () => {
		expect(pickResumableDraft([])).toBeNull();
	});

	it('ties break on created_at, then on descending id', () => {
		const a = mirror({
			id: 'a',
			created_at: '2026-01-01T00:00:00Z',
			updated_at: '2026-01-01T00:00:00Z'
		});
		const b = mirror({
			id: 'b',
			created_at: '2026-01-01T00:00:00Z',
			updated_at: '2026-01-01T00:00:00Z'
		});

		expect(pickResumableDraft([a, b])).toBe(b);
	});

	it('with a prompt id, resumes only a matching answer', () => {
		const matching = mirror({ id: 'q', answered_prompt_id: 'q1' });

		expect(pickResumableDraft([matching], 'q1')).toBe(matching);
	});

	it('with a prompt id, refuses an unrelated draft', () => {
		const unrelated = mirror({ id: 'u', answered_prompt_id: null });

		expect(pickResumableDraft([unrelated], 'q1')).toBeNull();
	});

	it('with a prompt id, does not skip past the newest to find a match', () => {
		const newest = mirror({
			id: 'newest',
			answered_prompt_id: null,
			updated_at: '2026-03-01T00:00:00Z'
		});
		const older = mirror({
			id: 'older',
			answered_prompt_id: 'q1',
			updated_at: '2026-01-01T00:00:00Z'
		});

		expect(pickResumableDraft([newest, older], 'q1')).toBeNull();
	});

	it('treats a body of only NBSP as emptied — trim() strips it like ordinary spaces', () => {
		// U+00A0 is in the whitespace set JS's String.prototype.trim() strips, so this must land
		// in the same bucket as '   ' above, not slip through as "has words".
		const nbspOnly = mirror({ id: 'nbsp', status: 'draft', body: '  ', title: null });

		expect(pickResumableDraft([nbspOnly])).toBeNull();
	});

	it('BOUNDARY GAP: a body of only zero-width spaces is treated as "has words"', () => {
		// U+200B is Unicode category Format, not Space_Separator, so trim() does NOT strip it —
		// hasWords() sees a non-empty string. The result is a banner claiming "you were writing
		// this" over what is, visually, an empty page: exactly the untrue-copy failure the
		// plan's own emptiness guard (§13) exists to prevent for '   '. Documenting current
		// behaviour, not asserting it is correct — see Findings Summary.
		const zwspOnly = mirror({ id: 'zwsp', status: 'draft', body: '​', title: null });

		expect(pickResumableDraft([zwspOnly])).toBe(zwspOnly);
	});

	it('an explicit empty-string answeredPromptId is NOT treated as "no filter" — only null is', () => {
		// The page always normalises a bare `?prompt=` to `null` before calling this (the `|| null`
		// in +page.svelte's answeredPromptId derivation), so '' never actually reaches here in
		// production. But pickResumableDraft is exported and typed to accept any `string | null`,
		// and only checks `!== null` — a future caller who passes '' directly (skipping that
		// normalisation) gets "match nothing" (every real draft's answered_prompt_id is null or a
		// real id, never ''), not "no filter". Pinning the actual contract, not a guess at intent.
		const draft = mirror({ id: 'd', answered_prompt_id: null });

		expect(pickResumableDraft([draft], '')).toBeNull();
	});
});
