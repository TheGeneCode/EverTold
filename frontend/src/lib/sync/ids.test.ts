import { describe, expect, it } from 'vitest';
import { uuidv7 } from '$lib/sync/ids';

/**
 * These ids are minted offline and stored by the server as-is, so a malformed one is a 422
 * the Journaler never sees an explanation for. The layout assertions are the contract with
 * `models/base.py:new_id`; the ordering assertions are what keeps a burst of offline writes
 * from colliding with itself.
 */

const UUID_V7 = /^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;

describe('uuidv7', () => {
	it('matches the uuid v7 layout', () => {
		expect(uuidv7()).toMatch(UUID_V7);
	});

	it('sorts by creation time', () => {
		const earlier = uuidv7(1000);
		const later = uuidv7(2000);
		expect(earlier < later).toBe(true);
	});

	it('stays strictly ordered inside one millisecond', () => {
		const ids = Array.from({ length: 100 }, () => uuidv7(1_700_000_000_000));
		expect(new Set(ids).size).toBe(100);
		expect(ids).toEqual([...ids].sort());
	});
});
