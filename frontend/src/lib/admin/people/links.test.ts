import { describe, expect, it } from 'vitest';
import { linkStatusLabel, personLinkSummary } from '#lib/admin/people.ts';
import { strings } from '#lib/strings.ts';
import { link } from './helpers';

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
