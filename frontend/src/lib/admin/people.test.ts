import { describe, expect, it } from 'vitest';
import {
	deviceStatusLabel,
	lastSeenLabel,
	linkStatusLabel,
	personLinkSummary,
	roleLabel,
	sortPeople
} from '$lib/admin/people';
import type { AdminDevice, AdminLink, AdminPerson } from '$lib/api/admin';
import { strings } from '$lib/strings';

function person(overrides: Partial<AdminPerson> = {}): AdminPerson {
	return {
		id: 'p1',
		display_name: 'Grandma',
		is_steward: false,
		email: null,
		role: 'journaler',
		journal_id: 'j1',
		device_count: 0,
		latest_link_state: null,
		nudge: true,
		digest: true,
		answered: true,
		journals: [],
		default_surface: null,
		...overrides
	};
}

function link(overrides: Partial<AdminLink> = {}): AdminLink {
	return {
		id: 'l1',
		purpose: 'claim',
		state: 'active',
		created_at: '2026-07-01T00:00:00Z',
		expires_at: '2026-08-03T00:00:00Z',
		used_at: null,
		...overrides
	};
}

function device(overrides: Partial<AdminDevice> = {}): AdminDevice {
	return {
		id: 'd1',
		label: 'iPhone',
		created_at: '2026-07-01T00:00:00Z',
		last_seen_at: '2026-07-19T10:00:00Z',
		revoked_at: null,
		is_current: false,
		...overrides
	};
}

describe('roleLabel', () => {
	it('names a journaler in plain words, with no glossary jargon', () => {
		expect(roleLabel(person())).toBe(strings.admin.roleJournaler);
	});

	it('names a viewer', () => {
		expect(roleLabel(person({ role: 'viewer', journal_id: 'j1' }))).toBe(strings.admin.roleViewer);
	});

	it('names the steward as the helper', () => {
		expect(roleLabel(person({ is_steward: true, role: 'steward' }))).toBe(
			strings.admin.roleSteward
		);
	});

	it('prefers the steward label even when the role field disagrees', () => {
		expect(roleLabel(person({ is_steward: true, role: 'journaler' }))).toBe(
			strings.admin.roleSteward
		);
	});

	it('falls back to the viewer label for a role value outside the three known strings', () => {
		// The backend contract only ever sends the three literals, but the wire shape isn't
		// enforced at runtime — documents the current fallback rather than adding validation.
		const garbage = person({ role: 'ghost' as AdminPerson['role'], is_steward: false });

		expect(roleLabel(garbage)).toBe(strings.admin.roleViewer);
	});
});

describe('linkStatusLabel', () => {
	const now = new Date('2026-07-20T12:00:00Z');

	it('reports an active link with its date', () => {
		// Built in local time: an instant expressed in UTC lands on the previous calendar day
		// for anyone west of Greenwich, and the label deliberately renders the viewer's day.
		const expires = new Date(2026, 7, 3, 12, 0);

		const label = linkStatusLabel(link({ expires_at: expires.toISOString() }), now);

		expect(label).toContain('August');
		expect(label).toContain('3');
	});

	it('reports a used link', () => {
		expect(linkStatusLabel(link({ state: 'used', used_at: '2026-07-19T00:00:00Z' }), now)).toBe(
			strings.admin.linkUsed
		);
	});

	it('reports a used link even when the state field lags behind used_at', () => {
		expect(linkStatusLabel(link({ used_at: '2026-07-19T00:00:00Z' }), now)).toBe(
			strings.admin.linkUsed
		);
	});

	it('reports an expired link', () => {
		expect(linkStatusLabel(link({ state: 'expired' }), now)).toBe(strings.admin.linkExpired);
	});

	it('treats an expiry exactly at now as expired, matching the backend boundary', () => {
		expect(linkStatusLabel(link({ expires_at: now.toISOString() }), now)).toBe(
			strings.admin.linkExpired
		);
	});

	it('treats an expiry one millisecond later as still active', () => {
		const later = new Date(now.getTime() + 1).toISOString();

		expect(linkStatusLabel(link({ expires_at: later }), now)).not.toBe(strings.admin.linkExpired);
	});

	it('handles no link at all', () => {
		expect(linkStatusLabel(null, now)).toBe(strings.admin.linkNone);
	});

	it('prefers "used" over "expired" for a link that was used and then aged out', () => {
		const label = linkStatusLabel(
			link({ state: 'used', used_at: '2026-07-01T00:00:00Z', expires_at: '2026-07-02T00:00:00Z' }),
			now
		);

		expect(label).toBe(strings.admin.linkUsed);
	});

	it('throws a RangeError formatting an unparseable expires_at on an otherwise-active link', () => {
		// linkActive() formats expires_at with Intl.DateTimeFormat, which throws on an
		// Invalid Date rather than degrading — documented here, not fixed, mirroring the
		// project's existing convention of pinning deliberate-deferral crashes (health.test.ts).
		expect(() => linkStatusLabel(link({ expires_at: 'not-a-date' }), now)).toThrow(RangeError);
	});

	it('throws a RangeError formatting an empty-string expires_at', () => {
		expect(() => linkStatusLabel(link({ expires_at: '' }), now)).toThrow(RangeError);
	});
});

describe('personLinkSummary', () => {
	// The people list only ever has `latest_link_state`, never a real link record — this must
	// stay date-free. `admin/+page.svelte` used to fake an `AdminLink` with `expires_at: ''`
	// and feed it to `linkStatusLabel` for the 'active' case, which threw the exact RangeError
	// pinned above (`linkStatusLabel` on an empty `expires_at`) on every render of a person
	// with an active, unclaimed link — the ordinary state right after creating anyone.
	it('reports no link', () => {
		expect(personLinkSummary(null)).toBe(strings.admin.linkNone);
	});

	it('reports an active link without needing (or faking) a date', () => {
		expect(personLinkSummary('active')).toBe(strings.admin.linkWaiting);
	});

	it('reports a used link', () => {
		expect(personLinkSummary('used')).toBe(strings.admin.linkUsed);
	});

	it('reports an expired link', () => {
		expect(personLinkSummary('expired')).toBe(strings.admin.linkExpired);
	});
});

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

describe('sortPeople', () => {
	it('puts journalers first, then viewers, then the steward', () => {
		const sorted = sortPeople([
			person({ id: 's', display_name: 'Sam', is_steward: true, role: 'steward' }),
			person({ id: 'v', display_name: 'Ray', role: 'viewer' }),
			person({ id: 'j', display_name: 'Grandma' })
		]);

		expect(sorted.map((entry) => entry.id)).toEqual(['j', 'v', 's']);
	});

	it('is alphabetical within a role', () => {
		const sorted = sortPeople([
			person({ id: '1', display_name: 'Nan' }),
			person({ id: '2', display_name: 'Grandma' }),
			person({ id: '3', display_name: 'Pop' })
		]);

		expect(sorted.map((entry) => entry.display_name)).toEqual(['Grandma', 'Nan', 'Pop']);
	});

	it('handles an empty list', () => {
		expect(sortPeople([])).toEqual([]);
	});

	it('does not mutate the array it was given', () => {
		const original = [
			person({ id: 's', display_name: 'Sam', is_steward: true, role: 'steward' }),
			person({ id: 'j', display_name: 'Grandma' })
		];

		sortPeople(original);

		expect(original.map((entry) => entry.id)).toEqual(['s', 'j']);
	});

	it('ranks by is_steward even when the role field disagrees (a journaler flagged as steward)', () => {
		const sorted = sortPeople([
			person({ id: 'j', display_name: 'Ann', role: 'journaler' }),
			person({ id: 's', display_name: 'Zed', is_steward: true, role: 'journaler' })
		]);

		expect(sorted.map((entry) => entry.id)).toEqual(['j', 's']);
	});

	it('preserves the original relative order for duplicate display names (stable sort)', () => {
		const first = person({ id: 'a', display_name: 'Sam' });
		const second = person({ id: 'b', display_name: 'Sam' });

		const sorted = sortPeople([second, first]);

		expect(sorted.map((entry) => entry.id)).toEqual(['b', 'a']);
	});

	it('orders accented names by locale comparison, not by code point', () => {
		// 'Á' sorts after 'Z' by raw UTF-16 code point, but a human (and localeCompare) puts
		// it with the As.
		const sorted = sortPeople([
			person({ id: 'z', display_name: 'Zoe' }),
			person({ id: 'a', display_name: 'Ánge' })
		]);

		expect(sorted.map((entry) => entry.id)).toEqual(['a', 'z']);
	});
});
