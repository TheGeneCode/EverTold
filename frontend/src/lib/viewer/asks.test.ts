import { describe, expect, it } from 'vitest';
import type { Ask } from '#lib/api/asks.ts';
import type { MirrorPrompt } from '#lib/sync/db.ts';
import { makeJournal, makePrompt } from '#lib/sync/test-helpers.ts';
import {
	askStatus,
	askStatusLabel,
	canChangeAsk,
	mergeAsks,
	type AskListItem
} from '#lib/viewer/asks.ts';
import { strings } from '#lib/strings.ts';

/**
 * The no-leak rule lives here: the mirror knows a question was answered, only the server knows
 * whether the answer is readable, and no branch may invent an entry id from the first fact.
 */

function prompt(overrides: Partial<MirrorPrompt> = {}): MirrorPrompt {
	return {
		...makePrompt({
			id: 'prompt-1',
			journal_id: 'j-mary',
			source: 'custom',
			author_person_id: 'ruth',
			author_display_name: 'Ruth'
		}),
		is_deleted: 0,
		...overrides
	};
}

function ask(overrides: Partial<Ask> = {}): Ask {
	return {
		id: 'prompt-1',
		journal_id: 'j-mary',
		journal_title: "Mary's journal",
		journaler_display_name: 'Mary',
		rendered_text: 'What did you do today?',
		source: 'custom',
		state: 'pile',
		about_entry_id: null,
		answered: false,
		answer_entry_id: null,
		answer_entry_title: null,
		created_at: '2026-01-01T00:00:00Z',
		...overrides
	};
}

const MARY = makeJournal({ id: 'j-mary', journaler_person_id: 'mary' });

describe('askStatus', () => {
	it('waiting when the prompt is in the pile', () => {
		expect(askStatus(prompt({ state: 'pile' }), undefined)).toEqual({ kind: 'waiting' });
	});

	it('answered with a readable answer links to it', () => {
		const status = askStatus(
			prompt({ state: 'answered' }),
			ask({ state: 'answered', answered: true, answer_entry_id: 'e1' })
		);

		expect(status).toEqual({ kind: 'answered', entryId: 'e1' });
	});

	it('answered privately never yields an entry id', () => {
		// The server told us the question was answered and deliberately did not name an entry:
		// the answer is not one this person may read, and they must never learn it exists.
		const status = askStatus(
			prompt({ state: 'answered' }),
			ask({ state: 'answered', answered: false, answer_entry_id: null })
		);

		expect(status).toEqual({ kind: 'answered-unresolved' });
		expect(Object.values(status)).not.toContain('e1');
		expect('entryId' in status).toBe(false);
	});

	it('offline answered question is unresolved, not waiting', () => {
		expect(askStatus(prompt({ state: 'answered' }), undefined)).toEqual({
			kind: 'answered-unresolved'
		});
	});

	it('trusts the server over a mirror row that has not caught up', () => {
		// The push ack has not landed, so the mirror still says `pile` — but the server has
		// already seen the answer written, and a readable one is a link either way.
		const status = askStatus(
			prompt({ state: 'pile' }),
			ask({ state: 'answered', answered: true, answer_entry_id: 'e9' })
		);

		expect(status).toEqual({ kind: 'answered', entryId: 'e9' });
	});

	it('an entry id alone is enough — `answered: false` alongside it is never consulted', () => {
		// `askStatus` branches on `answer_entry_id` only. If the server ever sent an id
		// alongside `answered: false` (a contract the two fields are not supposed to allow, but
		// nothing here enforces it), the id would still win and produce a link. Pinning the
		// current behaviour so a future change to this precedence is a deliberate one.
		const status = askStatus(
			prompt({ state: 'answered' }),
			ask({ state: 'answered', answered: false, answer_entry_id: 'e1' })
		);

		expect(status).toEqual({ kind: 'answered', entryId: 'e1' });
	});

	it('a prompt whose journal is in neither the mirror nor the resolved rows still resolves', () => {
		// Covers the case the mirror knows nothing about the journal at all — a stale prompt
		// left over after a grant revoke, say. `askStatus` never looks at `journal_id`, so this
		// must behave identically to any other prompt.
		const status = askStatus(prompt({ journal_id: 'j-unknown', state: 'pile' }), undefined);

		expect(status).toEqual({ kind: 'waiting' });
	});
});

describe('askStatusLabel', () => {
	it('never names an entry', () => {
		const labels = [
			askStatusLabel({ kind: 'waiting' }, 'Mary'),
			askStatusLabel({ kind: 'answered', entryId: 'e1' }, 'Mary'),
			askStatusLabel({ kind: 'answered-unresolved' }, 'Mary')
		];

		for (const label of labels) {
			expect(label).not.toContain('e1');
			expect(label).not.toContain('The wedding');
		}
	});

	it('says only that it is waiting, without naming anybody', () => {
		expect(askStatusLabel({ kind: 'waiting' }, 'Mary')).toBe(strings.viewer.askWaiting);
	});

	it('credits the journaler for an answered question', () => {
		expect(askStatusLabel({ kind: 'answered-unresolved' }, 'Mary')).toBe(
			strings.viewer.askAnswered('Mary')
		);
	});
});

describe('canChangeAsk', () => {
	function item(status: AskListItem['status']): AskListItem {
		return { prompt: prompt(), status, journalerName: 'Mary' };
	}

	it('true while waiting', () => {
		expect(canChangeAsk(item({ kind: 'waiting' }))).toBe(true);
	});

	it('false once answered', () => {
		expect(canChangeAsk(item({ kind: 'answered', entryId: 'e1' }))).toBe(false);
	});

	it('false when answered but unresolved', () => {
		expect(canChangeAsk(item({ kind: 'answered-unresolved' }))).toBe(false);
	});
});

describe('mergeAsks', () => {
	it('a just-typed offline question still appears', () => {
		const merged = mergeAsks([prompt({ id: 'local-1' })], [], [MARY]);

		expect(merged).toHaveLength(1);
		expect(merged[0].prompt.id).toBe('local-1');
		expect(merged[0].status).toEqual({ kind: 'waiting' });
		expect(merged[0].journalerName).toBe('Mary');
	});

	it('names the journaler from the server row when no journal is cached', () => {
		const merged = mergeAsks([prompt()], [ask({ journaler_display_name: 'Mary' })], []);

		expect(merged[0].journalerName).toBe('Mary');
	});

	it('leaves the name empty rather than guessing when nothing knows it', () => {
		const merged = mergeAsks([prompt({ journal_id: 'j-unknown' })], [], []);

		expect(merged[0].journalerName).toBe('');
	});

	it('matches a server row to its prompt by id, not by position', () => {
		const merged = mergeAsks(
			[prompt({ id: 'p-1' }), prompt({ id: 'p-2' })],
			[ask({ id: 'p-2', state: 'answered', answered: true, answer_entry_id: 'e2' })],
			[MARY]
		);

		expect(merged[0].status).toEqual({ kind: 'waiting' });
		expect(merged[1].status).toEqual({ kind: 'answered', entryId: 'e2' });
	});

	it('keeps the mirror order it was given', () => {
		const merged = mergeAsks([prompt({ id: 'p-2' }), prompt({ id: 'p-1' })], [], [MARY]);

		expect(merged.map((item) => item.prompt.id)).toEqual(['p-2', 'p-1']);
	});

	it('a duplicate id in the resolved rows: the later one wins', () => {
		// `byId` is built with `new Map(resolved.map(...))`, so a repeated key overwrites rather
		// than erroring — pinning that a duplicate (a retried fetch concatenated upstream, say)
		// degrades to "last write wins" instead of crashing the screen.
		const merged = mergeAsks(
			[prompt({ id: 'p-1' })],
			[
				ask({ id: 'p-1', state: 'answered', answered: true, answer_entry_id: 'e-old' }),
				ask({ id: 'p-1', state: 'answered', answered: true, answer_entry_id: 'e-new' })
			],
			[MARY]
		);

		expect(merged[0].status).toEqual({ kind: 'answered', entryId: 'e-new' });
	});

	it('ignores a resolved row with no matching mirror prompt', () => {
		// `mergeAsks` iterates the *prompts*, not the resolved rows — a server row for a question
		// this device has never mirrored (a second device asked it) must not conjure a phantom
		// list item.
		const merged = mergeAsks(
			[prompt({ id: 'p-1' })],
			[ask({ id: 'p-other', journal_id: 'j-mary' })],
			[MARY]
		);

		expect(merged).toHaveLength(1);
		expect(merged[0].prompt.id).toBe('p-1');
	});

	it('an empty prompt list yields an empty result, even with resolved rows and journals present', () => {
		const merged = mergeAsks([], [ask()], [MARY]);

		expect(merged).toEqual([]);
	});

	it('a later duplicate journal id in the cached list overwrites the earlier name', () => {
		const merged = mergeAsks(
			[prompt()],
			[],
			[MARY, { ...MARY, journaler_display_name: 'Mary Two' }]
		);

		expect(merged[0].journalerName).toBe('Mary Two');
	});
});
