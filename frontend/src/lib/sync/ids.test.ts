import { describe, expect, it } from 'vitest';
import { uuidv7 } from '#lib/sync/ids.ts';

/**
 * These ids are minted offline and stored by the server as-is, so a malformed one is a 422
 * the Journaler never sees an explanation for. The layout assertions are the contract with
 * `models/base.py:new_id`; the ordering assertions are what keeps a burst of offline writes
 * from colliding with itself.
 */

const UUID_V7 = /^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;

/**
 * Pulls the 48-bit ms and the 12-bit counter (rand_a) back out of a minted id, so the
 * overflow and backward-clock tests can assert on the encoded value directly instead of
 * inferring it from sort order -- which the random tail makes non-deterministic once two ids
 * share both the ms and the counter.
 */
function decode(id: string): { ms: number; counter: number } {
	const hex = id.replace(/-/g, '');
	return {
		ms: Number(BigInt(`0x${hex.slice(0, 12)}`)),
		counter: parseInt(hex.slice(13, 16), 16)
	};
}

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

/**
 * The generator keeps a module-level high-water mark, so these all pass a `now` strictly
 * greater than any earlier test's in this file to land on a clean "new millisecond" branch,
 * matching the pattern the tests above already establish.
 */
describe('uuidv7 monotonic clock guards', () => {
	it('pins the timestamp to the high-water mark when the clock steps backward', () => {
		const first = uuidv7(6_000_000_000_000);
		const second = uuidv7(1_000_000_000_000); // an earlier `now` -- clock stepped back

		expect(second > first).toBe(true);
		expect(decode(second).ms).toBeGreaterThanOrEqual(6_000_000_000_000);
	});

	it('clamps to the high-water mark at the now=0 boundary', () => {
		uuidv7(7_000_000_000_000);
		const id = uuidv7(0);

		expect(id).toMatch(UUID_V7);
		expect(decode(id).ms).toBeGreaterThanOrEqual(7_000_000_000_000);
	});

	it('rolls the clock forward instead of wrapping the counter past 4095', () => {
		const fixedMs = 8_000_000_000_000;
		const ids = Array.from({ length: 4097 }, () => uuidv7(fixedMs));
		const decoded = ids.map(decode);

		// Calls 1-4096 (counter 0..4095) share the fixed millisecond.
		expect(decoded.slice(0, 4096).every((d) => d.ms === fixedMs)).toBe(true);
		expect(decoded[4095].counter).toBe(4095);
		// The 4097th call would have wrapped the counter back to 0 -- indistinguishable
		// from the very first call at this ms once the version/variant bits are OR'd in --
		// so the clock moves forward by one millisecond instead.
		expect(decoded[4096].ms).toBe(fixedMs + 1);
		expect(decoded[4096].counter).toBe(0);
		expect(new Set(ids).size).toBe(4097);
		expect(ids).toEqual([...ids].sort());
	});

	it('encodes the 48-bit max timestamp exactly', () => {
		const maxMs = 2 ** 48 - 1;
		const id = uuidv7(maxMs);

		expect(id).toMatch(UUID_V7);
		expect(decode(id).ms).toBe(maxMs);
	});

	it('documents that a timestamp above the 48-bit field truncates', () => {
		// Bit 48 falls entirely outside the 6 timestamp bytes, so it is silently dropped.
		// Only Date.now() feeds this in production, and it cannot reach this value before
		// the year 10889 -- captured here as a known limitation, not a regression guard.
		const id = uuidv7(2 ** 48);
		expect(decode(id).ms).toBe(0);
	});
});
