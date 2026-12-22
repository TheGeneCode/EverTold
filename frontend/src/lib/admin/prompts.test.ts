import { describe, expect, it } from 'vitest';
import type { AdminPerson, PersonJournal } from '#lib/api/admin.ts';
import {
	groupByState,
	movePrompt,
	reorderable,
	sourceLabel,
	stewardAlsoAskCandidates
} from '#lib/admin/prompts.ts';
import { makePrompt } from '#lib/sync/test-helpers.ts';
import { strings } from '#lib/strings.ts';

/** A custom pile question — the only kind the Steward's reorder controls act on. */
function custom(id: string, position: number, createdAt = '2026-01-01T00:00:00Z') {
	return makePrompt({ id, source: 'custom', state: 'pile', position, created_at: createdAt });
}

describe('groupByState', () => {
	it('orders the sections what-is-live, what-is-queued, then history', () => {
		const groups = groupByState([
			makePrompt({ id: 'a', state: 'skipped' }),
			makePrompt({ id: 'b', state: 'pile' }),
			makePrompt({ id: 'c', state: 'answered' }),
			makePrompt({ id: 'd', state: 'offered' }),
			makePrompt({ id: 'e', state: 'snoozed' })
		]);

		expect(groups.map((group) => group.state)).toEqual([
			'offered',
			'pile',
			'snoozed',
			'answered',
			'skipped'
		]);
	});

	it('drops empty sections rather than showing a heading over nothing', () => {
		const groups = groupByState([makePrompt({ id: 'a', state: 'pile' })]);

		expect(groups).toHaveLength(1);
		expect(groups[0].heading).toBe(strings.adminPrompts.pileHeading);
		expect(groups[0].prompts.map((prompt) => prompt.id)).toEqual(['a']);
	});

	it('returns nothing at all for an empty pile', () => {
		expect(groupByState([])).toEqual([]);
	});
});

describe('sourceLabel', () => {
	it('distinguishes a family question from a library one', () => {
		expect(sourceLabel(makePrompt({ source: 'custom' }))).toBe(strings.adminPrompts.sourceCustom);
		expect(sourceLabel(makePrompt({ source: 'reservoir' }))).toBe(
			strings.adminPrompts.sourceReservoir
		);
	});
});

describe('reorderable', () => {
	it('keeps only custom questions still waiting', () => {
		const rows = [
			custom('c0', 0),
			makePrompt({ id: 'res', source: 'reservoir', state: 'pile' }),
			makePrompt({ id: 'gone', source: 'custom', state: 'answered' }),
			makePrompt({ id: 'live', source: 'custom', state: 'offered' })
		];

		expect(reorderable(rows).map((prompt) => prompt.id)).toEqual(['c0']);
	});

	it('sorts by position, falling back to creation order for a tie', () => {
		const rows = [
			custom('later', 1, '2026-01-03T00:00:00Z'),
			custom('tied-b', 0, '2026-01-02T00:00:00Z'),
			custom('tied-a', 0, '2026-01-01T00:00:00Z')
		];

		expect(reorderable(rows).map((prompt) => prompt.id)).toEqual(['tied-a', 'tied-b', 'later']);
	});
});

describe('movePrompt', () => {
	it('swaps a question with the one above it', () => {
		const rows = [custom('a', 0), custom('b', 1), custom('c', 2)];

		expect(movePrompt(rows, 'b', -1)).toEqual([
			{ id: 'b', position: 0 },
			{ id: 'a', position: 1 }
		]);
	});

	it('swaps a question with the one below it', () => {
		const rows = [custom('a', 0), custom('b', 1), custom('c', 2)];

		expect(movePrompt(rows, 'a', 1)).toEqual([
			{ id: 'b', position: 0 },
			{ id: 'a', position: 1 }
		]);
	});

	it('does nothing at the top of the pile', () => {
		expect(movePrompt([custom('a', 0), custom('b', 1)], 'a', -1)).toEqual([]);
	});

	it('does nothing at the bottom of the pile', () => {
		expect(movePrompt([custom('a', 0), custom('b', 1)], 'b', 1)).toEqual([]);
	});

	it('does nothing for a single-question pile', () => {
		expect(movePrompt([custom('a', 0)], 'a', 1)).toEqual([]);
	});

	it('does nothing for a prompt that is not reorderable at all', () => {
		const rows = [custom('a', 0), makePrompt({ id: 'res', source: 'reservoir', state: 'pile' })];

		expect(movePrompt(rows, 'res', -1)).toEqual([]);
		expect(movePrompt(rows, 'never-seen', 1)).toEqual([]);
	});

	it('closes a gap left by a retired question, because it renumbers rather than swapping', () => {
		// `compose_custom` assigns max+1, so retiring the middle question leaves 0 and 2.
		const rows = [custom('a', 0), custom('c', 2)];

		expect(movePrompt(rows, 'c', -1)).toEqual([
			{ id: 'c', position: 0 },
			{ id: 'a', position: 1 }
		]);
	});

	it('still reorders when two questions share a position, where a bare swap would be a no-op', () => {
		// Reachable when two devices compose offline against the same mirror snapshot.
		const rows = [custom('a', 0, '2026-01-01T00:00:00Z'), custom('b', 0, '2026-01-02T00:00:00Z')];

		expect(movePrompt(rows, 'b', -1)).toEqual([{ id: 'a', position: 1 }]);
	});

	it('emits no write for a question whose position already matches its new index', () => {
		const rows = [custom('a', 0), custom('b', 1), custom('c', 2)];

		// Moving the last two swaps only those two; 'a' keeps position 0 and is left alone.
		expect(movePrompt(rows, 'c', -1)).toEqual([
			{ id: 'c', position: 1 },
			{ id: 'b', position: 2 }
		]);
	});

	it('never emits a negative position, which the server refuses (422)', () => {
		const rows = [custom('a', 3), custom('b', 7)];

		for (const write of movePrompt(rows, 'b', -1)) {
			expect(write.position).toBeGreaterThanOrEqual(0);
		}
	});

	it('leaves the input array untouched', () => {
		const rows = [custom('a', 0), custom('b', 1)];

		movePrompt(rows, 'b', -1);

		expect(rows.map((prompt) => prompt.id)).toEqual(['a', 'b']);
	});
});

describe('stewardAlsoAskCandidates', () => {
	const journal = (overrides: Partial<PersonJournal>): PersonJournal => ({
		journal_id: 'j',
		journal_title: 't',
		journaler_display_name: 'N',
		relation: 'writes',
		retired: false,
		...overrides
	});
	const person = (journals: PersonJournal[]): AdminPerson =>
		({ id: 'p', display_name: 'P', journals }) as unknown as AdminPerson;

	it('keeps writes-only, not retired, not current, deduped, sorted by name', () => {
		const people = [
			person([
				journal({ journal_id: 'cur', journaler_display_name: 'Current' }),
				journal({ journal_id: 'r', journaler_display_name: 'Reader', relation: 'reads' }),
				journal({ journal_id: 'gone', journaler_display_name: 'Gone', retired: true }),
				journal({ journal_id: 'z', journaler_display_name: 'Zed' })
			]),
			person([
				journal({ journal_id: 'z', journaler_display_name: 'Zed' }),
				journal({ journal_id: 'a', journaler_display_name: 'Ann' })
			])
		];

		expect(stewardAlsoAskCandidates(people, 'cur')).toEqual([
			{ journalId: 'a', name: 'Ann' },
			{ journalId: 'z', name: 'Zed' }
		]);
	});
});
