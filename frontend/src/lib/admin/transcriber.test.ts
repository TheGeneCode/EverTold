import { describe, expect, it } from 'vitest';
import { formatDate } from '#lib/admin/people.ts';
import { helperSeenLabel } from '#lib/admin/transcriber.ts';
import { strings } from '#lib/strings.ts';

const NOW = new Date(2026, 11, 30, 0, 30);
const at = (day: number, hour: number) => new Date(2026, 11, day, hour).toISOString();

describe('helperSeenLabel', () => {
	it('buckets by calendar day', () => {
		expect(helperSeenLabel(null, NOW)).toBe(strings.adminVoice.helperNeverSeen);
		expect(helperSeenLabel(at(30, 0), NOW)).toBe(strings.adminVoice.helperSeenToday);
		expect(helperSeenLabel(at(29, 23), NOW)).toBe(strings.adminVoice.helperSeenYesterday);
		expect(helperSeenLabel(at(28, 23), NOW)).toBe(
			strings.adminVoice.helperSeenOn(formatDate(at(28, 23)))
		);
	});

	it('reads a time ahead of this device as today', () => {
		expect(helperSeenLabel(at(31, 1), NOW)).toBe(strings.adminVoice.helperSeenToday);
	});
});
