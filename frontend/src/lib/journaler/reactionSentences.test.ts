import { describe, expect, it } from 'vitest';
import { HOME_LIMIT, reactionSentences } from './reactionSentences';
import type { MirrorReaction } from '$lib/sync/db';
import { makeReaction } from '$lib/sync/test-helpers';
import { strings } from '$lib/strings';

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
