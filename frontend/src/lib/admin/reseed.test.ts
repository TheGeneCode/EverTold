import { describe, expect, it } from 'vitest';
import { reseedRecord, reseedValue } from '#lib/admin/reseed.ts';

interface Row {
	id: string;
	name: string;
}

const rows = (...pairs: [string, string][]): Row[] => pairs.map(([id, name]) => ({ id, name }));

describe('reseedValue', () => {
	it('takes the server value on the first load, where nothing can have been edited', () => {
		expect(reseedValue('UTC', undefined, 'Europe/Berlin')).toBe('Europe/Berlin');
	});

	it('takes the server value when the field still shows what the server last said', () => {
		expect(reseedValue('UTC', 'UTC', 'Europe/Berlin')).toBe('Europe/Berlin');
	});

	it('keeps an in-flight edit rather than replacing it with the server value', () => {
		expect(reseedValue('Europe/Oslo', 'UTC', 'UTC')).toBe('Europe/Oslo');
	});

	it('keeps an in-flight edit even when the server changed underneath it', () => {
		expect(reseedValue('Europe/Oslo', 'UTC', 'Europe/Berlin')).toBe('Europe/Oslo');
	});

	it('works for values that are not strings', () => {
		expect(reseedValue(7, 3, 5)).toBe(7);
		expect(reseedValue(3, 3, 5)).toBe(5);
	});

	it('treats a cleared number field (NaN) as an edit against a real previous value', () => {
		// This is exactly what `cadenceN` becomes when the Steward empties the `<input
		// type="number">` it's bound to — Svelte sets the bound value to NaN, not "" or undefined.
		expect(reseedValue(NaN, 3, 3)).toBe(NaN);
	});

	it('reseeds a field sitting at NaN when the server last said NaN too, rather than sticking there', () => {
		// `NaN !== NaN` is always true in JS, so a plain inequality check could never tell
		// "still shows what the server last said" from "the Steward changed it" here, and the
		// field would be stuck on NaN forever. `Object.is` is what makes this case behave like
		// every other unedited field. Not reachable through this repo's three callers — no
		// server response here carries NaN — but the helper is shared and generic.
		expect(reseedValue(NaN, NaN, 7)).toBe(7);
	});

	it('documents that comparison is by reference, so a fresh object with identical content looks like an edit forever', () => {
		// Every real caller in this codebase only ever passes reseedValue strings/numbers/enum
		// values, which is what keeps this safe today. Passing an object or array — which a future
		// caller adopting this helper elsewhere might reasonably try — breaks the "untouched field
		// still tracks the server" half of the contract, because a freshly-fetched object is never
		// `===` to the one from the previous fetch even when their contents are identical.
		const previouslySeededFrom = { tz: 'UTC' };
		const stillHoldingThatSameShape = { tz: 'UTC' };
		expect(
			reseedValue(stillHoldingThatSameShape, previouslySeededFrom, { tz: 'Europe/Oslo' })
		).toBe(stillHoldingThatSameShape);
	});
});

describe('reseedRecord', () => {
	const id = (row: Row) => row.id;
	const name = (row: Row) => row.name;

	it('seeds every field from the server on the first load', () => {
		expect(reseedRecord({}, [], rows(['a', 'Family'], ['b', 'Friends']), id, name)).toEqual({
			a: 'Family',
			b: 'Friends'
		});
	});

	it('keeps an edited field while reseeding its untouched neighbour', () => {
		const previous = rows(['a', 'Family'], ['b', 'Friends']);
		const next = rows(['a', 'Family'], ['b', 'Old friends']);

		expect(reseedRecord({ a: 'Close family', b: 'Friends' }, previous, next, id, name)).toEqual({
			a: 'Close family',
			b: 'Old friends'
		});
	});

	it('drops a row the reload no longer returns rather than leaving its field behind', () => {
		const previous = rows(['a', 'Family'], ['b', 'Friends']);

		expect(
			reseedRecord({ a: 'Family', b: 'Friends' }, previous, rows(['a', 'Family']), id, name)
		).toEqual({ a: 'Family' });
	});

	it('seeds a row that appeared since the previous load', () => {
		const next = rows(['a', 'Family'], ['b', 'Friends']);

		expect(reseedRecord({ a: 'Close family' }, rows(['a', 'Family']), next, id, name)).toEqual({
			a: 'Close family',
			b: 'Friends'
		});
	});

	it('treats an emptied field as an edit, since an empty box is something the Steward typed', () => {
		expect(reseedRecord({ a: '' }, rows(['a', 'Family']), rows(['a', 'Family']), id, name)).toEqual(
			{
				a: ''
			}
		);
	});

	it('drops a deleted row while a sibling in-flight edit survives the very same reload', () => {
		const previous = rows(['a', 'Family'], ['b', 'Friends']);
		const next = rows(['a', 'Family']); // 'b' was deleted between loads

		expect(
			reseedRecord(
				{ a: 'Close family', b: 'Anything the Steward typed here' },
				previous,
				next,
				id,
				name
			)
		).toEqual({ a: 'Close family' });
	});
});
