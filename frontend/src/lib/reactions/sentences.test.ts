import { describe, expect, it } from 'vitest';
import { HOME_LIMIT, reactionSentences } from './sentences';
import type { MirrorReaction } from '#lib/sync/db.ts';
import { makeReaction } from '#lib/sync/test-helpers.ts';
import { strings } from '#lib/strings.ts';

/**
 * Pure unit tests for the sentence builder. No DOM, no Dexie — just the grouping and text
 * assembly logic that turns a list of reactions into readable family-facing sentences.
 */

/** A live (non-tombstoned) mirrored reaction, built from the wire-shaped `makeReaction`. */
function mirrorReaction(overrides: Parameters<typeof makeReaction>[0] = {}): MirrorReaction {
	return { ...makeReaction(overrides), is_deleted: 0 };
}

describe('reactionSentences', () => {
	it('one reaction becomes one sentence', () => {
		const rows = [mirrorReaction({ person_display_name: 'Jill', emoji: '❤️', label: 'a heart' })];

		const result = reactionSentences(rows);

		expect(result).toHaveLength(1);
		expect(result[0].text).toBe('Jill sent a heart ❤️');
	});

	it('two from one person join with and', () => {
		const rows = [
			mirrorReaction({
				person_id: 'jill',
				person_display_name: 'Jill',
				emoji: '❤️',
				label: 'a heart',
				created_at: '2026-01-01T00:00:00Z'
			}),
			mirrorReaction({
				id: 'reaction-2',
				person_id: 'jill',
				person_display_name: 'Jill',
				emoji: '🫂',
				label: 'a hug',
				created_at: '2026-01-01T00:01:00Z'
			})
		];

		const result = reactionSentences(rows);

		expect(result).toHaveLength(1);
		const gifts = strings.reactions.joinLast('a heart ❤️', 'a hug 🫂');
		expect(result[0].text).toBe(strings.reactions.sentence('Jill', gifts));
	});

	it('three from one person use commas then and', () => {
		const rows = [
			mirrorReaction({
				person_id: 'jill',
				person_display_name: 'Jill',
				emoji: '❤️',
				label: 'a heart',
				created_at: '2026-01-01T00:00:00Z'
			}),
			mirrorReaction({
				id: 'reaction-2',
				person_id: 'jill',
				person_display_name: 'Jill',
				emoji: '🫂',
				label: 'a hug',
				created_at: '2026-01-01T00:01:00Z'
			}),
			mirrorReaction({
				id: 'reaction-3',
				person_id: 'jill',
				person_display_name: 'Jill',
				emoji: '😊',
				label: 'a smile',
				created_at: '2026-01-01T00:02:00Z'
			})
		];

		const result = reactionSentences(rows);

		expect(result).toHaveLength(1);
		const joined = strings.reactions.joinLast('a heart ❤️, a hug 🫂', 'a smile 😊');
		expect(result[0].text).toBe(`Jill sent ${joined}`);
	});

	it('two people get two sentences', () => {
		const rows = [
			mirrorReaction({
				person_id: 'jill',
				person_display_name: 'Jill',
				emoji: '❤️',
				label: 'a heart'
			}),
			mirrorReaction({
				id: 'reaction-2',
				person_id: 'jack',
				person_display_name: 'Jack',
				emoji: '🚲',
				label: 'a bicycle'
			})
		];

		const result = reactionSentences(rows);

		expect(result).toHaveLength(2);
	});

	it('newest reactor first', () => {
		const rows = [
			mirrorReaction({
				person_id: 'jack',
				person_display_name: 'Jack',
				emoji: '❤️',
				label: 'a heart',
				created_at: '2026-01-01T00:00:00Z'
			}),
			mirrorReaction({
				id: 'reaction-2',
				person_id: 'jill',
				person_display_name: 'Jill',
				emoji: '❤️',
				label: 'a heart',
				created_at: '2026-01-01T00:01:00Z'
			})
		];

		const result = reactionSentences(rows);

		expect(result).toHaveLength(2);
		expect(result[0].personId).toBe('jill');
		expect(result[1].personId).toBe('jack');
	});

	it("a person's own emoji stay oldest first", () => {
		const rows = [
			mirrorReaction({
				person_id: 'jill',
				person_display_name: 'Jill',
				emoji: '❤️',
				label: 'a heart',
				created_at: '2026-01-01T00:00:00Z'
			}),
			mirrorReaction({
				id: 'reaction-2',
				person_id: 'jill',
				person_display_name: 'Jill',
				emoji: '🫂',
				label: 'a hug',
				created_at: '2026-01-01T00:01:00Z'
			})
		];

		const result = reactionSentences(rows);

		expect(result).toHaveLength(1);
		const heartIdx = result[0].text.indexOf('a heart');
		const hugIdx = result[0].text.indexOf('a hug');
		expect(heartIdx).toBeGreaterThanOrEqual(0);
		expect(heartIdx).toBeLessThan(hugIdx);
	});

	it('a null label degrades to something', () => {
		const rows = [
			mirrorReaction({
				person_id: 'jack',
				person_display_name: 'Jack',
				emoji: '👨‍👩‍👧',
				label: null
			})
		];

		const result = reactionSentences(rows);

		expect(result).toHaveLength(1);
		expect(result[0].text).toBe(`Jack sent ${strings.reactions.unnamed} 👨‍👩‍👧`);
	});

	it('a missing display name degrades to Someone', () => {
		const rows = [
			mirrorReaction({
				person_display_name: null,
				emoji: '❤️',
				label: 'a heart'
			})
		];

		const result = reactionSentences(rows);

		expect(result).toHaveLength(1);
		expect(result[0].text).toContain(strings.reactions.someone);
		expect(result[0].text).toContain('sent');
	});

	it('no reactions is an empty list', () => {
		const result = reactionSentences([]);

		expect(result).toEqual([]);
	});

	it('HOME_LIMIT is exported and equals 3', () => {
		expect(HOME_LIMIT).toBe(3);
	});

	it('four from one person keep commas throughout with and before the last', () => {
		const rows = [
			mirrorReaction({
				person_id: 'jill',
				person_display_name: 'Jill',
				emoji: '❤️',
				label: 'a heart',
				created_at: '2026-01-01T00:00:00Z'
			}),
			mirrorReaction({
				id: 'reaction-2',
				person_id: 'jill',
				person_display_name: 'Jill',
				emoji: '🫂',
				label: 'a hug',
				created_at: '2026-01-01T00:01:00Z'
			}),
			mirrorReaction({
				id: 'reaction-3',
				person_id: 'jill',
				person_display_name: 'Jill',
				emoji: '😊',
				label: 'a smile',
				created_at: '2026-01-01T00:02:00Z'
			}),
			mirrorReaction({
				id: 'reaction-4',
				person_id: 'jill',
				person_display_name: 'Jill',
				emoji: '🚲',
				label: 'a bicycle',
				created_at: '2026-01-01T00:03:00Z'
			})
		];

		const result = reactionSentences(rows);

		expect(result).toHaveLength(1);
		const joined = strings.reactions.joinLast('a heart ❤️, a hug 🫂, a smile 😊', 'a bicycle 🚲');
		expect(result[0].text).toBe(`Jill sent ${joined}`);
	});

	// Handoff risk area #2: neither this sort nor Home's own sort breaks a tie on `at` with a
	// secondary key (unlike `feed.ts`'s `feedItems`, which ties on `id`). This pins the actual,
	// currently-deterministic-only-by-accident result: `Array.prototype.sort` is stable, so a
	// tie resolves by which person's group was inserted into the `Map` first — i.e. the order
	// rows appear in the input array — not by any explicit rule.
	it('two people whose newest reaction ties on the same timestamp keep stable input order', () => {
		const rows = [
			mirrorReaction({
				person_id: 'jack',
				person_display_name: 'Jack',
				emoji: '❤️',
				label: 'a heart',
				created_at: '2026-01-01T00:00:00Z'
			}),
			mirrorReaction({
				id: 'reaction-2',
				person_id: 'jill',
				person_display_name: 'Jill',
				emoji: '🫂',
				label: 'a hug',
				created_at: '2026-01-01T00:00:00Z'
			})
		];

		const result = reactionSentences(rows);

		expect(result).toHaveLength(2);
		expect(result[0].personId).toBe('jack');
		expect(result[1].personId).toBe('jill');
	});

	it("sorts a person's own reactions into oldest-first even when the input array is not", () => {
		const rows = [
			mirrorReaction({
				person_id: 'jill',
				person_display_name: 'Jill',
				emoji: '🫂',
				label: 'a hug',
				created_at: '2026-01-01T00:01:00Z'
			}),
			mirrorReaction({
				id: 'reaction-2',
				person_id: 'jill',
				person_display_name: 'Jill',
				emoji: '❤️',
				label: 'a heart',
				created_at: '2026-01-01T00:00:00Z'
			})
		];

		const result = reactionSentences(rows);

		expect(result).toHaveLength(1);
		const heartIdx = result[0].text.indexOf('a heart');
		const hugIdx = result[0].text.indexOf('a hug');
		expect(heartIdx).toBeGreaterThanOrEqual(0);
		expect(heartIdx).toBeLessThan(hugIdx);
	});
});

describe('reactionSentences with a reader (youPersonId)', () => {
	it("the reader's own line is worded in the second person", () => {
		const rows = [
			mirrorReaction({
				person_id: 'jill',
				person_display_name: 'Jill',
				emoji: '❤️',
				label: 'a heart'
			})
		];

		const result = reactionSentences(rows, { youPersonId: 'jill' });

		expect(result).toHaveLength(1);
		expect(result[0].text).toBe(`${strings.reactions.you} sent a heart ❤️`);
		expect(result[0].isYou).toBe(true);
	});

	it("the reader's own line is pinned above newer reactors", () => {
		const rows = [
			mirrorReaction({
				person_id: 'jill',
				person_display_name: 'Jill',
				emoji: '❤️',
				label: 'a heart',
				created_at: '2026-01-01T00:00:00Z'
			}),
			mirrorReaction({
				id: 'reaction-2',
				person_id: 'jack',
				person_display_name: 'Jack',
				emoji: '🫂',
				label: 'a hug',
				created_at: '2026-01-01T00:05:00Z'
			})
		];

		const result = reactionSentences(rows, { youPersonId: 'jill' });

		expect(result).toHaveLength(2);
		expect(result[0].personId).toBe('jill');
		expect(result[0].isYou).toBe(true);
		expect(result[1].personId).toBe('jack');
		expect(result[1].isYou).toBe(false);
	});

	it('everyone else keeps newest-first order', () => {
		const rows = [
			mirrorReaction({
				person_id: 'jack',
				person_display_name: 'Jack',
				emoji: '❤️',
				label: 'a heart',
				created_at: '2026-01-01T00:00:00Z'
			}),
			mirrorReaction({
				id: 'reaction-2',
				person_id: 'jill',
				person_display_name: 'Jill',
				emoji: '❤️',
				label: 'a heart',
				created_at: '2026-01-01T00:01:00Z'
			})
		];

		const result = reactionSentences(rows, { youPersonId: 'someone-else' });

		expect(result).toHaveLength(2);
		expect(result[0].personId).toBe('jill');
		expect(result[1].personId).toBe('jack');
	});

	it('a second-person line still groups and joins', () => {
		const rows = [
			mirrorReaction({
				person_id: 'jill',
				person_display_name: 'Jill',
				emoji: '❤️',
				label: 'a heart',
				created_at: '2026-01-01T00:00:00Z'
			}),
			mirrorReaction({
				id: 'reaction-2',
				person_id: 'jill',
				person_display_name: 'Jill',
				emoji: '🫂',
				label: 'a hug',
				created_at: '2026-01-01T00:01:00Z'
			})
		];

		const result = reactionSentences(rows, { youPersonId: 'jill' });

		expect(result).toHaveLength(1);
		const joined = strings.reactions.joinLast('a heart ❤️', 'a hug 🫂');
		expect(result[0].text).toBe(`${strings.reactions.you} sent ${joined}`);
	});

	it('no youPersonId is exactly the phase-6 output', () => {
		const rows = [
			mirrorReaction({
				person_id: 'jill',
				person_display_name: 'Jill',
				emoji: '❤️',
				label: 'a heart'
			})
		];

		const withoutOptions = reactionSentences(rows);
		const withEmptyOptions = reactionSentences(rows, {});

		expect(withoutOptions).toEqual(withEmptyOptions);
		expect(withoutOptions[0].text).toBe('Jill sent a heart ❤️');
		expect(withoutOptions[0].isYou).toBe(false);
	});

	// Handoff risk area #2: `reactionSentences()` never checks `is_deleted` itself — the "no
	// reactor is ever the reader via a tombstoned row" invariant lives entirely in the caller
	// (`entryReactions`/`listEntryReactions` filter `is_deleted === 0` before a row ever reaches
	// this function; `mirrorReaction()` above always sets `is_deleted: 0` for that reason). This
	// feeds a tombstoned row directly, bypassing that caller filter, to pin what happens if the
	// invariant is ever broken: the dead row is still worded as "You" and still pinned first —
	// silently, with no error. Documented current behaviour, not asserted as correct.
	it('a tombstoned row matching youPersonId is still worded as You (caller filtering is the only guard)', () => {
		const rows: MirrorReaction[] = [
			{ ...makeReaction({ person_id: 'jill', person_display_name: 'Jill' }), is_deleted: 1 },
			mirrorReaction({
				id: 'reaction-2',
				person_id: 'jack',
				person_display_name: 'Jack',
				emoji: '🫂',
				label: 'a hug',
				created_at: '2026-01-01T00:05:00Z'
			})
		];

		const result = reactionSentences(rows, { youPersonId: 'jill' });

		expect(result).toHaveLength(2);
		expect(result[0].personId).toBe('jill');
		expect(result[0].isYou).toBe(true);
		expect(result[0].text.startsWith(strings.reactions.you)).toBe(true);
	});

	it('a null youPersonId names nobody in the second person', () => {
		const rows = [
			mirrorReaction({
				person_id: 'jill',
				person_display_name: 'Jill',
				emoji: '❤️',
				label: 'a heart'
			}),
			mirrorReaction({
				id: 'reaction-2',
				person_id: 'jack',
				person_display_name: 'Jack',
				emoji: '🫂',
				label: 'a hug'
			})
		];

		const result = reactionSentences(rows, { youPersonId: null });

		expect(result.every((s) => !s.isYou)).toBe(true);
		expect(result.every((s) => !s.text.startsWith(strings.reactions.you))).toBe(true);
	});
});
