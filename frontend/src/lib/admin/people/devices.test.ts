import { describe, expect, it } from 'vitest';
import { deviceStatusLabel, lastSeenLabel, partitionDevices } from '#lib/admin/people.ts';
import { strings } from '#lib/strings.ts';
import { device } from './helpers';

describe('lastSeenLabel', () => {
	it('says today for a same-day timestamp', () => {
		const now = new Date(2026, 6, 20, 12, 0);
		const seen = new Date(2026, 6, 20, 10, 0);

		expect(lastSeenLabel(device({ last_seen_at: seen.toISOString() }), now)).toBe(
			strings.admin.lastSeenToday
		);
	});

	it('says yesterday across a midnight boundary only hours apart', () => {
		const now = new Date(2026, 6, 20, 0, 30);
		const seen = new Date(2026, 6, 19, 23, 30);

		expect(lastSeenLabel(device({ last_seen_at: seen.toISOString() }), now)).toBe(
			strings.admin.lastSeenYesterday
		);
	});

	it('says today for two timestamps nearly 24 hours apart on the same calendar day', () => {
		const now = new Date(2026, 6, 20, 23, 59);
		const seen = new Date(2026, 6, 20, 0, 1);

		expect(lastSeenLabel(device({ last_seen_at: seen.toISOString() }), now)).toBe(
			strings.admin.lastSeenToday
		);
	});

	it('handles yesterday across a month boundary', () => {
		const now = new Date(2026, 7, 1, 9, 0);
		const seen = new Date(2026, 6, 31, 22, 0);

		expect(lastSeenLabel(device({ last_seen_at: seen.toISOString() }), now)).toBe(
			strings.admin.lastSeenYesterday
		);
	});

	it('formats an older date', () => {
		const now = new Date(2026, 6, 20, 12, 0);
		const seen = new Date(2026, 6, 15, 12, 0);

		expect(lastSeenLabel(device({ last_seen_at: seen.toISOString() }), now)).toContain('15');
	});

	it('says yesterday across the US spring-forward transition (a 23-hour calendar day)', () => {
		// 2026-03-08 is the US DST start (clocks skip 02:00->03:00), so the elapsed wall-clock
		// time between these two instants is only ~23.5 hours on a machine observing that
		// zone. sameDay() compares calendar fields only, so it is unaffected either way — this
		// pins that the calendar-day contract holds across the one day of the year real
		// elapsed-time arithmetic would get wrong.
		const now = new Date(2026, 2, 9, 1, 30);
		const seen = new Date(2026, 2, 8, 1, 0);

		expect(lastSeenLabel(device({ last_seen_at: seen.toISOString() }), now)).toBe(
			strings.admin.lastSeenYesterday
		);
	});

	it('treats a same-day future timestamp (a few minutes of clock skew) as today', () => {
		const now = new Date(2026, 6, 20, 12, 0);
		const seen = new Date(2026, 6, 20, 12, 5);

		expect(lastSeenLabel(device({ last_seen_at: seen.toISOString() }), now)).toBe(
			strings.admin.lastSeenToday
		);
	});

	it('renders a last_seen_at two days in the future via the older-date branch, not "today"', () => {
		// Documents current behaviour rather than fixing it: there is no future-aware branch,
		// so a clock-skewed device reports as an ordinary past date instead of anything
		// distinguishing "in the future".
		const now = new Date(2026, 6, 20, 12, 0);
		const seen = new Date(2026, 6, 22, 12, 0);

		const label = lastSeenLabel(device({ last_seen_at: seen.toISOString() }), now);

		expect(label).not.toBe(strings.admin.lastSeenToday);
		expect(label).toContain('22');
	});

	it('throws a RangeError formatting an unparseable last_seen_at', () => {
		const now = new Date(2026, 6, 20, 12, 0);

		expect(() => lastSeenLabel(device({ last_seen_at: 'not-a-date' }), now)).toThrow(RangeError);
	});
});

describe('deviceStatusLabel', () => {
	it('reports a revoked device rather than when it was last used', () => {
		expect(deviceStatusLabel(device({ revoked_at: '2026-07-19T00:00:00Z' }))).toBe(
			strings.admin.deviceRevoked
		);
	});

	it('falls through to the last-seen phrasing for a live device', () => {
		const now = new Date(2026, 6, 20, 12, 0);
		const seen = new Date(2026, 6, 20, 8, 0);

		expect(deviceStatusLabel(device({ last_seen_at: seen.toISOString() }), now)).toBe(
			strings.admin.lastSeenToday
		);
	});
});

describe('partitionDevices', () => {
	it('splits live from revoked', () => {
		const devices = [
			device({ id: 'd1', revoked_at: '2026-07-19T00:00:00Z' }),
			device({ id: 'd2', revoked_at: null }),
			device({ id: 'd3', revoked_at: '2026-07-18T00:00:00Z' })
		];

		const result = partitionDevices(devices);

		expect(result.live).toHaveLength(1);
		expect(result.previous).toHaveLength(2);
	});

	it('preserves server order within each list', () => {
		const devices = [
			device({ id: 'd1', revoked_at: '2026-07-19T00:00:00Z' }),
			device({ id: 'd2', revoked_at: null }),
			device({ id: 'd3', revoked_at: '2026-07-18T00:00:00Z' }),
			device({ id: 'd4', revoked_at: null })
		];

		const result = partitionDevices(devices);

		expect(result.live.map((d) => d.id)).toEqual(['d2', 'd4']);
		expect(result.previous.map((d) => d.id)).toEqual(['d1', 'd3']);
	});

	it('handles an all-live list', () => {
		const devices = [device({ id: 'd1' }), device({ id: 'd2' })];

		const result = partitionDevices(devices);

		expect(result.live).toHaveLength(2);
		expect(result.previous).toEqual([]);
	});

	it('handles an all-revoked list', () => {
		const devices = [
			device({ id: 'd1', revoked_at: '2026-07-19T00:00:00Z' }),
			device({ id: 'd2', revoked_at: '2026-07-18T00:00:00Z' })
		];

		const result = partitionDevices(devices);

		expect(result.live).toEqual([]);
		expect(result.previous).toHaveLength(2);
	});

	it('handles an empty list', () => {
		const result = partitionDevices([]);

		expect(result.live).toEqual([]);
		expect(result.previous).toEqual([]);
	});

	it('does not mutate the array it was given', () => {
		const original = [
			device({ id: 'd1', revoked_at: '2026-07-19T00:00:00Z' }),
			device({ id: 'd2', revoked_at: null })
		];

		partitionDevices(original);

		expect(original.map((d) => d.id)).toEqual(['d1', 'd2']);
	});
});
