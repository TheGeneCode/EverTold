import { describe, expect, it } from 'vitest';
import {
	deviceStatusLabel,
	lastSeenLabel,
	linkStatusLabel,
	partitionDevices,
	personLinkSummary,
	personRelationshipLines,
	personSummary,
	readJournals,
	relationshipLabels,
	roleLabel,
	sortPeople,
	writtenJournalId
} from '$lib/admin/people';
import type { AdminPerson, AdminDevice, AdminLink, PersonJournal } from '$lib/api/admin';
import { strings } from '$lib/strings';

function person(overrides: Partial<AdminPerson> = {}): AdminPerson {
	// `roles` defaults from the (possibly overridden) `role`, so every existing single-role
	// fixture keeps working without having to name both — only a genuinely multi-role fixture
	// needs to pass `roles` explicitly.
	const role = overrides.role ?? 'journaler';
	return {
		id: 'p1',
		display_name: 'Grandma',
		is_steward: false,
		email: null,
		roles: [role],
		role,
		journal_id: 'j1',
		device_count: 0,
		latest_link_state: null,
		nudge: true,
		digest: true,
		answered: true,
		asked: true,
		journals: [],
		default_surface: null,
		removed_at: null,
		...overrides
	};
}

function journal(overrides: Partial<PersonJournal> = {}): PersonJournal {
	return {
		journal_id: 'j1',
		journal_title: "Grandma's journal",
		journaler_display_name: 'Grandma',
		relation: 'writes',
		retired: false,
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

	it('prefers `roles` over the singular `role` field when they disagree', () => {
		// `roles` is the honest list; `role` is only the historical primary-role fallback for a
		// response that predates it. A response carrying both must trust `roles`.
		expect(roleLabel(person({ role: 'journaler', roles: ['steward'] }))).toBe(
			strings.admin.roleSteward
		);
	});

	it('falls back to the viewer label for a role value outside the three known strings', () => {
		// The backend contract only ever sends the three literals, but the wire shape isn't
		// enforced at runtime — documents the current fallback rather than adding validation.
		const garbage = person({ role: 'ghost' as AdminPerson['role'], is_steward: false });

		expect(roleLabel(garbage)).toBe(strings.admin.roleViewer);
	});

	it('names one role unchanged', () => {
		expect(roleLabel(person({ roles: ['journaler'] }))).toBe(strings.admin.roleJournaler);
	});

	it('names both roles for a Steward who writes', () => {
		expect(roleLabel(person({ roles: ['journaler', 'steward'] }))).toBe(
			strings.admin.roleJoin([strings.admin.roleJournaler, strings.admin.roleSteward])
		);
	});

	it('names both for a Journaler who reads', () => {
		expect(roleLabel(person({ roles: ['journaler', 'viewer'] }))).toBe(
			strings.admin.roleJoin([strings.admin.roleJournaler, strings.admin.roleViewer])
		);
	});

	it('falls back to the singular role when `roles` is empty', () => {
		expect(roleLabel(person({ roles: [], role: 'viewer' }))).toBe(strings.admin.roleViewer);
	});

	it('falls back to the singular role when `roles` is missing entirely, not just empty', () => {
		// The wire type says `roles` is always present, but a row cached in IndexedDB before
		// this phase shipped — or a test fixture built by hand — can still hand this function
		// `undefined`. `person.roles?.length` must treat that the same as `[]`, not throw on
		// `.length` of undefined.
		const stale = person({ role: 'journaler' });
		delete (stale as { roles?: unknown }).roles;

		expect(roleLabel(stale)).toBe(strings.admin.roleJournaler);
	});

	it('names all three roles at once, joined in order', () => {
		expect(roleLabel(person({ roles: ['journaler', 'viewer', 'steward'] }))).toBe(
			strings.admin.roleJoin([
				strings.admin.roleJournaler,
				strings.admin.roleViewer,
				strings.admin.roleSteward
			])
		);
	});

	it('repeats the label for a duplicate role rather than de-duplicating (documents current behaviour)', () => {
		// Nothing in `roleLabel` de-dupes `roles` before mapping it to labels — the server never
		// sends a role twice, so this pins what a malformed/hand-built list actually renders
		// rather than asserting a de-dupe guarantee that doesn't exist.
		expect(roleLabel(person({ roles: ['journaler', 'journaler'] }))).toBe(
			strings.admin.roleJoin([strings.admin.roleJournaler, strings.admin.roleJournaler])
		);
	});

	it('falls back to the viewer label for a garbage entry inside `roles`, not just inside `role`', () => {
		// The existing "falls back to the viewer label" test above only exercises the fallback
		// on the singular `role` field; the per-entry ternary inside the `roles.map(...)` is a
		// separate fallback that needed its own coverage.
		const garbageRoles = ['journaler', 'ghost'] as unknown as AdminPerson['roles'];

		expect(roleLabel(person({ roles: garbageRoles }))).toBe(
			strings.admin.roleJoin([strings.admin.roleJournaler, strings.admin.roleViewer])
		);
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

	it('ranks purely on `roles`/`role`, ignoring `is_steward` directly — equal ranks keep input order', () => {
		// `is_steward` is no longer consulted by `roleRank` at all; both of these carry
		// `roles: ['journaler']` (the default derived from `role`), so they tie and the stable
		// sort below just preserves the order they were passed in.
		const sorted = sortPeople([
			person({ id: 'j', display_name: 'Ann', role: 'journaler' }),
			person({ id: 's', display_name: 'Zed', is_steward: true, role: 'journaler' })
		]);

		expect(sorted.map((entry) => entry.id)).toEqual(['j', 's']);
	});

	it('puts a Steward who writes with the writers', () => {
		const stewardWriter = person({
			id: 's',
			display_name: 'Sam',
			is_steward: true,
			roles: ['journaler', 'steward']
		});
		const viewer = person({ id: 'v', display_name: 'Ray', role: 'viewer' });
		const bareSteward = person({ id: 'b', display_name: 'Bea', is_steward: true, role: 'steward' });

		const sorted = sortPeople([bareSteward, viewer, stewardWriter]);

		expect(sorted.map((entry) => entry.id)).toEqual(['s', 'v', 'b']);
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

	it('ranks on the singular `role` when `roles` is empty, same fallback `roleLabel` uses', () => {
		// `roleRank` reads `person.roles?.[0] ?? person.role` — an empty array's `[0]` is
		// `undefined`, which the `??` must still catch and fall through to `role`. A person with
		// `roles: []` and `role: 'viewer'` must sort with the viewers, not crash and not sort as
		// a journaler by accident.
		const sorted = sortPeople([
			person({ id: 'v', display_name: 'Ray', roles: [], role: 'viewer' }),
			person({ id: 'j', display_name: 'Grandma', role: 'journaler' })
		]);

		expect(sorted.map((entry) => entry.id)).toEqual(['j', 'v']);
	});
});

describe('writtenJournalId', () => {
	it('returns the written journal', () => {
		const both = person({
			journals: [journal({ relation: 'writes' }), journal({ journal_id: 'j2', relation: 'reads' })]
		});

		expect(writtenJournalId(both)).toBe('j1');
	});

	it('returns null for a pure Viewer', () => {
		const viewer = person({ journals: [journal({ relation: 'reads' })] });

		expect(writtenJournalId(viewer)).toBeNull();
	});

	it('returns null for a null person', () => {
		expect(writtenJournalId(null)).toBeNull();
	});

	it('returns null when `journals` is missing entirely, not just empty', () => {
		// Mirrors the `roles`-missing case above: `person?.journals?.find` must tolerate a row
		// that predates this phase (or a hand-built fixture) with no `journals` key at all.
		const stale = person({ journals: [] });
		delete (stale as { journals?: unknown }).journals;

		expect(writtenJournalId(stale)).toBeNull();
	});

	it('returns the first writes entry when two are present, rather than throwing on the ambiguity', () => {
		// The domain should never produce two "writes" entries for one person, but `.find` picks
		// array order silently rather than flagging the conflict — documents that behaviour.
		const doubled = person({
			journals: [
				journal({ journal_id: 'first-writes', relation: 'writes' }),
				journal({ journal_id: 'second-writes', relation: 'writes' })
			]
		});

		expect(writtenJournalId(doubled)).toBe('first-writes');
	});
});

describe('readJournals', () => {
	it('excludes the written one', () => {
		const both = person({
			journals: [
				journal({ relation: 'writes' }),
				journal({ journal_id: 'j2', journaler_display_name: 'Sibling', relation: 'reads' })
			]
		});

		expect(readJournals(both)).toEqual([
			journal({ journal_id: 'j2', journaler_display_name: 'Sibling', relation: 'reads' })
		]);
	});

	it('returns an empty list for a null person', () => {
		expect(readJournals(null)).toEqual([]);
	});

	it('returns an empty list when `journals` is missing entirely, not just empty', () => {
		const stale = person({ journals: [] });
		delete (stale as { journals?: unknown }).journals;

		expect(readJournals(stale)).toEqual([]);
	});

	it('keeps every reads entry, including duplicate journal_ids, without de-duplicating', () => {
		// Two grants pointing at the same journal shouldn't occur, but `readJournals` is a plain
		// `.filter` with no de-dupe step — documents that both survive rather than one being
		// silently dropped.
		const duplicateReads = person({
			journals: [
				journal({ journal_id: 'j2', journaler_display_name: 'Sibling', relation: 'reads' }),
				journal({ journal_id: 'j2', journaler_display_name: 'Sibling', relation: 'reads' })
			]
		});

		expect(readJournals(duplicateReads)).toHaveLength(2);
	});

	it('drops a retired entry and keeps a live one from the same person', () => {
		const viewer = person({
			journals: [
				journal({ journal_id: 'j2', journaler_display_name: 'Sibling', relation: 'reads' }),
				journal({
					journal_id: 'j3',
					journaler_display_name: 'Gone',
					relation: 'reads',
					retired: true
				})
			]
		});

		expect(readJournals(viewer)).toEqual([
			journal({ journal_id: 'j2', journaler_display_name: 'Sibling', relation: 'reads' })
		]);
	});

	it('leaves a retired writes entry out of scope', () => {
		const journaler = person({ journals: [journal({ relation: 'writes', retired: true })] });

		expect(readJournals(journaler)).toEqual([]);
	});

	it('drops both when a duplicated reads entry is retired on every copy', () => {
		// Combines the two pre-existing "documents current behaviour" cases above: the retired
		// filter is a plain `&&` on the same `.filter` that already doesn't de-dupe, so it must
		// compose the same way for every copy, not just the first.
		const bothRetired = person({
			journals: [
				journal({
					journal_id: 'j2',
					journaler_display_name: 'Sibling',
					relation: 'reads',
					retired: true
				}),
				journal({
					journal_id: 'j2',
					journaler_display_name: 'Sibling',
					relation: 'reads',
					retired: true
				})
			]
		});

		expect(readJournals(bothRetired)).toEqual([]);
	});

	it('keeps only the live copy when a duplicated reads entry has one retired and one live version', () => {
		const mixedDuplicate = person({
			journals: [
				journal({
					journal_id: 'j2',
					journaler_display_name: 'Sibling',
					relation: 'reads',
					retired: true
				}),
				journal({
					journal_id: 'j2',
					journaler_display_name: 'Sibling',
					relation: 'reads',
					retired: false
				})
			]
		});

		expect(readJournals(mixedDuplicate)).toEqual([
			journal({
				journal_id: 'j2',
				journaler_display_name: 'Sibling',
				relation: 'reads',
				retired: false
			})
		]);
	});
});

describe('relationshipLabels', () => {
	it('names the specific journal a Viewer reads, not a generic "the journal" (BACKLOG: main admin page)', () => {
		const viewer = person({
			role: 'viewer',
			roles: ['viewer'],
			journal_id: null,
			journals: [
				journal({ journal_id: 'j2', journaler_display_name: 'Sibling', relation: 'reads' })
			]
		});

		expect(relationshipLabels(viewer)).toEqual([strings.admin.readsJournal('Sibling')]);
	});

	it('names every journal a multi-journal Viewer reads, in journals-array order', () => {
		const viewer = person({
			role: 'viewer',
			roles: ['viewer'],
			journal_id: null,
			journals: [
				journal({ journal_id: 'j2', journaler_display_name: 'Sibling', relation: 'reads' }),
				journal({ journal_id: 'j3', journaler_display_name: 'Pops', relation: 'reads' })
			]
		});

		expect(relationshipLabels(viewer)).toEqual([
			strings.admin.readsJournal('Sibling'),
			strings.admin.readsJournal('Pops')
		]);
	});

	it('orders writes before reads before steward for someone holding all three', () => {
		const person3 = person({
			roles: ['journaler', 'viewer', 'steward'],
			is_steward: true,
			journals: [
				journal({ relation: 'writes' }),
				journal({ journal_id: 'j2', journaler_display_name: 'Sibling', relation: 'reads' })
			]
		});

		expect(relationshipLabels(person3)).toEqual([
			strings.admin.writesJournal,
			strings.admin.readsJournal('Sibling'),
			strings.admin.isSteward
		]);
	});

	it('is empty for a Viewer with no current grant', () => {
		const viewer = person({
			role: 'viewer',
			roles: ['viewer'],
			journal_id: null,
			journals: []
		});

		expect(relationshipLabels(viewer)).toEqual([]);
	});

	it('omits a retired read journal — the Viewer no longer has that access', () => {
		// `PersonJournalOut.retired` exists specifically so a screen can tell a live grant from
		// one whose journaler has since been removed (backend: `people/service.py::remove_person`
		// retires the journal but leaves the Grant and the `journals` entry in place). `readJournals`
		// excludes retired entries, matching the server-side rule already in
		// `api/admin/people.py::_person_grants`, so `relationshipLabels` never names access the Viewer
		// does not have.
		const viewer = person({
			role: 'viewer',
			roles: ['viewer'],
			journal_id: null,
			journals: [
				journal({
					journal_id: 'j2',
					journaler_display_name: 'Sibling',
					relation: 'reads',
					retired: true
				})
			]
		});

		expect(relationshipLabels(viewer)).toEqual([]);
	});

	it('still names a live read alongside a retired one', () => {
		const viewer = person({
			role: 'viewer',
			roles: ['viewer'],
			journal_id: null,
			journals: [
				journal({ journal_id: 'j2', journaler_display_name: 'Sibling', relation: 'reads' }),
				journal({
					journal_id: 'j3',
					journaler_display_name: 'Gone',
					relation: 'reads',
					retired: true
				})
			]
		});

		expect(relationshipLabels(viewer)).toEqual([strings.admin.readsJournal('Sibling')]);
	});

	it('still names the journal a removed Journaler writes', () => {
		const journaler = person({
			roles: ['journaler'],
			journals: [journal({ relation: 'writes', retired: true })]
		});

		expect(relationshipLabels(journaler)).toEqual([strings.admin.writesJournal]);
	});

	it('names only what a Journaler-who-also-reads writes when their only read grant is retired', () => {
		// Handoff risk area 1: a person holding both `journaler` and `viewer` whose sole read
		// grant is retired must still get `writesJournal` from `relationshipLabels` — the
		// retired-read filter must not empty out an otherwise-non-empty list.
		const writerWhoOnceRead = person({
			roles: ['journaler', 'viewer'],
			journals: [
				journal({ relation: 'writes' }),
				journal({
					journal_id: 'j2',
					journaler_display_name: 'Sibling',
					relation: 'reads',
					retired: true
				})
			]
		});

		expect(relationshipLabels(writerWhoOnceRead)).toEqual([strings.admin.writesJournal]);
	});
});

describe('personRelationshipLines', () => {
	it('says the Viewer reads nothing when their only grant is retired', () => {
		const viewer = person({
			role: 'viewer',
			roles: ['viewer'],
			journal_id: null,
			journals: [
				journal({
					journal_id: 'j2',
					journaler_display_name: 'Sibling',
					relation: 'reads',
					retired: true
				})
			]
		});

		expect(personRelationshipLines(viewer)).toEqual([strings.admin.readsNothing]);
	});

	it('says the Viewer reads nothing when their grant was revoked', () => {
		const viewer = person({ role: 'viewer', roles: ['viewer'], journal_id: null, journals: [] });

		expect(personRelationshipLines(viewer)).toEqual([strings.admin.readsNothing]);
	});

	it('falls back to roleLabel when the journals array is missing entirely', () => {
		const stale = person({ role: 'viewer', roles: ['viewer'], journal_id: null, journals: [] });
		delete (stale as { journals?: unknown }).journals;

		expect(personRelationshipLines(stale)).toEqual([roleLabel(stale)]);
	});

	it('never adds the fallback for a Steward whose only retired grant is hidden', () => {
		const steward = person({
			role: 'steward',
			roles: ['steward'],
			is_steward: true,
			journal_id: null,
			journals: [journal({ relation: 'reads', retired: true })]
		});

		expect(personRelationshipLines(steward)).toEqual([strings.admin.isSteward]);
	});

	it('never says "reads nothing" for a Journaler-who-also-reads whose only read grant is retired', () => {
		// Handoff risk area 1, at the `personRelationshipLines` layer: `relationshipLabels` is
		// non-empty here (`writesJournal`), so the function must return that directly and never
		// reach the `readsNothing` branch, even though this person does hold the `viewer` role.
		const writerWhoOnceRead = person({
			roles: ['journaler', 'viewer'],
			journals: [
				journal({ relation: 'writes' }),
				journal({
					journal_id: 'j2',
					journaler_display_name: 'Sibling',
					relation: 'reads',
					retired: true
				})
			]
		});

		expect(personRelationshipLines(writerWhoOnceRead)).toEqual([strings.admin.writesJournal]);
	});

	it('says the Viewer reads nothing via the singular `role` fallback when `roles` is empty', () => {
		// Handoff risk area 3: `roles: []` must fall through to `person.role` the same way
		// `roleLabel` and `roleRank` do, and still land on `readsNothing` rather than skipping to
		// the `roleLabel` fallback just because `roles` itself is empty.
		const viewer = person({ role: 'viewer', roles: [], journal_id: null, journals: [] });

		expect(personRelationshipLines(viewer)).toEqual([strings.admin.readsNothing]);
	});

	it('says the Viewer reads nothing via the singular `role` fallback when `roles` is missing entirely', () => {
		const viewer = person({ role: 'viewer', roles: [], journal_id: null, journals: [] });
		delete (viewer as { roles?: unknown }).roles;

		expect(personRelationshipLines(viewer)).toEqual([strings.admin.readsNothing]);
	});
});

describe('personSummary', () => {
	it('joins the named relationships instead of the generic role label', () => {
		const viewer = person({
			role: 'viewer',
			roles: ['viewer'],
			journal_id: null,
			journals: [
				journal({ journal_id: 'j2', journaler_display_name: 'Sibling', relation: 'reads' })
			]
		});

		expect(personSummary(viewer)).toBe(strings.admin.readsJournal('Sibling'));
	});

	it('says the Viewer reads nothing rather than "Reads the journal" when no grant is live', () => {
		const viewer = person({
			role: 'viewer',
			roles: ['viewer'],
			journal_id: null,
			journals: []
		});

		expect(personSummary(viewer)).toBe(strings.admin.readsNothing);
	});

	it('joins every relationship, not just the first, for someone holding all three', () => {
		// `relationshipLabels` itself is covered for ordering above; this closes the gap that no
		// test exercised `personSummary`'s join of more than one label — the exact shape the
		// people-list row renders for a Steward who also writes and reads.
		const person3 = person({
			roles: ['journaler', 'viewer', 'steward'],
			is_steward: true,
			journals: [
				journal({ relation: 'writes' }),
				journal({ journal_id: 'j2', journaler_display_name: 'Sibling', relation: 'reads' })
			]
		});

		expect(personSummary(person3)).toBe(
			strings.admin.roleJoin([
				strings.admin.writesJournal,
				strings.admin.readsJournal('Sibling'),
				strings.admin.isSteward
			])
		);
	});
});
