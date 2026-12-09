import { describe, expect, it } from 'vitest';
import { formatClock } from '#lib/voice/clock.ts';

describe('formatClock', () => {
	it.each([
		[0, '0:00'],
		[999, '0:00'],
		[1_000, '0:01'],
		[59_999, '0:59'],
		[60_000, '1:00'],
		[20 * 60 * 1000, '20:00'],
		[-5_000, '0:00'],
		[Number.NaN, '0:00'],
		[Number.POSITIVE_INFINITY, '0:00']
	])('formats %s ms as %s', (ms, expected) => {
		expect(formatClock(ms)).toBe(expected);
	});
});
