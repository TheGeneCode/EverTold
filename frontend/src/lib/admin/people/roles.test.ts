import { describe, expect, it } from 'vitest';
import { roleLabel, sortPeople } from '#lib/admin/people.ts';
import type { AdminPerson } from '#lib/api/admin.ts';
import { strings } from '#lib/strings.ts';
import { person } from './helpers';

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
