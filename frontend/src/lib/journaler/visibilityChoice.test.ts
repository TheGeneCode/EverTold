import { describe, expect, it } from 'vitest';
import { strings } from '#lib/strings.ts';
import { decideVisibility, initialSelection, type VisibilityTargets } from './visibilityChoice';

describe('initialSelection', () => {
	it("returns the custom entry's targets", () => {
		expect(
			initialSelection({ visibility: 'custom', audience_ids: ['a1'], person_ids: ['p1'] })
		).toEqual({ audience_ids: ['a1'], person_ids: ['p1'] });
	});

	it('is empty for a non-custom entry even with lists', () => {
		expect(
			initialSelection({ visibility: 'standing', audience_ids: ['a1'], person_ids: ['p1'] })
		).toEqual({ audience_ids: [], person_ids: [] });
	});

	it('treats undefined (old mirror row) and null (undisclosed) as empty', () => {
		const empty = { audience_ids: [], person_ids: [] };
		expect(initialSelection({ visibility: 'custom' })).toEqual(empty);
		expect(
			initialSelection({ visibility: 'custom', audience_ids: null, person_ids: null })
		).toEqual(empty);
	});

	it('returns copies', () => {
		const entry = { visibility: 'custom' as const, audience_ids: ['a1'], person_ids: ['p1'] };
		initialSelection(entry).person_ids.push('p2');
		expect(entry.person_ids).toEqual(['p1']);
	});
});

const none: VisibilityTargets = { audience_ids: [], person_ids: [] };
const oneGroup: VisibilityTargets = { audience_ids: ['a1'], person_ids: [] };
const onePerson: VisibilityTargets = { audience_ids: [], person_ids: ['p1'] };
const both: VisibilityTargets = { audience_ids: ['a1'], person_ids: ['p1'] };

describe('decideVisibility — the ordinary two options', () => {
	it('standing → private saves private and leaves the picking state', () => {
		const decision = decideVisibility('standing', 'private', none);

		expect(decision.save).toEqual({ visibility: 'private', targets: none });
		expect(decision.customMode).toBe(false);
		expect(decision.clearSelection).toBe(true);
		expect(decision.notice).toBeNull();
	});

	it('private → standing saves standing', () => {
		expect(decideVisibility('private', 'standing', none).save).toEqual({
			visibility: 'standing',
			targets: none
		});
	});

	it('re-choosing the visibility the entry already has saves nothing', () => {
		// A no-op PUT burns a rev, which pushes a phantom change to every synced client.
		expect(decideVisibility('private', 'private', none).save).toBeNull();
		expect(decideVisibility('standing', 'standing', none).save).toBeNull();
	});

	it('leaving custom for standing discards the pending selection', () => {
		const decision = decideVisibility('custom', 'standing', both);

		expect(decision.clearSelection).toBe(true);
		expect(decision.customMode).toBe(false);
		expect(decision.save).toEqual({ visibility: 'standing', targets: none });
	});
});

describe('decideVisibility — entering the picking state', () => {
	it('choosing custom with nothing picked stays in the picking state', () => {
		// The regression this module exists for: reverting to private must not also hide the
		// list, or there is no way to ever pick anyone.
		const decision = decideVisibility('standing', 'custom', none);

		expect(decision.customMode).toBe(true);
		expect(decision.clearSelection).toBe(false);
		expect(decision.notice).toBe(strings.publish.emptyCustomFallback);
	});

	it('choosing custom with nothing picked falls back to private', () => {
		expect(decideVisibility('standing', 'custom', none).save).toEqual({
			visibility: 'private',
			targets: none
		});
	});

	it('the private fallback is skipped when the entry is already private', () => {
		const decision = decideVisibility('private', 'custom', none);

		expect(decision.save).toBeNull();
		expect(decision.customMode).toBe(true);
		expect(decision.notice).toBe(strings.publish.emptyCustomFallback);
	});

	it('an already-custom entry with nothing picked falls back to private and says so', () => {
		// Unticking the last box: shared-with-nobody is not a state we leave an entry in.
		const decision = decideVisibility('custom', 'custom', none);

		expect(decision.save).toEqual({ visibility: 'private', targets: none });
		expect(decision.notice).toBe(strings.publish.emptyCustomFallback);
		expect(decision.customMode).toBe(true);
	});
});

describe('decideVisibility — committing real targets', () => {
	it('one group is enough', () => {
		const decision = decideVisibility('standing', 'custom', oneGroup);

		expect(decision.save).toEqual({ visibility: 'custom', targets: oneGroup });
		expect(decision.notice).toBeNull();
		expect(decision.customMode).toBe(true);
	});

	it('one person is enough', () => {
		expect(decideVisibility('standing', 'custom', onePerson).save).toEqual({
			visibility: 'custom',
			targets: onePerson
		});
	});

	it('groups and people travel together', () => {
		expect(decideVisibility('private', 'custom', both).save).toEqual({
			visibility: 'custom',
			targets: both
		});
	});

	it('an already-custom entry still saves, because the targets may have changed', () => {
		// `set_visibility` is replace-all, so a changed selection must reach the server even
		// though the visibility value itself is unchanged.
		expect(decideVisibility('custom', 'custom', oneGroup).save).toEqual({
			visibility: 'custom',
			targets: oneGroup
		});
	});

	it('never clears a selection it just committed', () => {
		expect(decideVisibility('custom', 'custom', both).clearSelection).toBe(false);
	});
});
