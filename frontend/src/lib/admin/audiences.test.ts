import { describe, expect, it } from 'vitest';
import {
	defaultAudienceLabel,
	eligibleMembers,
	memberSummary,
	missingDefaultWarning
} from '#lib/admin/audiences.ts';
import type { AdminAudience, AdminPerson } from '#lib/api/admin.ts';
import { strings } from '#lib/strings.ts';

function person(overrides: Partial<AdminPerson> = {}): AdminPerson {
	const role = overrides.role ?? 'viewer';
	return {
		id: 'p1',
		display_name: 'Ann',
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

function audience(overrides: Partial<AdminAudience> = {}): AdminAudience {
	return {
		id: 'a1',
		journal_id: 'j1',
		name: 'Family',
		member_ids: [],
		is_default: false,
		shared_entry_count: 0,
		...overrides
	};
}

describe('eligibleMembers', () => {
	it('excludes the journaler themselves', () => {
		const people = [
			person({ id: 'j', display_name: 'Grandma', role: 'journaler' }),
			person({ id: 'v1', display_name: 'Ann' }),
			person({ id: 'v2', display_name: 'Bob' })
		];

		expect(eligibleMembers(people, 'j1').map((entry) => entry.id)).toEqual(['v1', 'v2']);
	});

	it('excludes people from another journal', () => {
		const people = [person({ id: 'v1', journal_id: 'j1' }), person({ id: 'v2', journal_id: 'j2' })];

		expect(eligibleMembers(people, 'j1').map((entry) => entry.id)).toEqual(['v1']);
	});

	it('excludes the steward, who reads nothing by virtue of the role', () => {
		const people = [person({ id: 's', is_steward: true, role: 'steward' }), person({ id: 'v1' })];

		expect(eligibleMembers(people, 'j1').map((entry) => entry.id)).toEqual(['v1']);
	});

	it('returns empty when nobody can read yet', () => {
		const people = [person({ id: 'j', role: 'journaler' })];

		expect(eligibleMembers(people, 'j1')).toEqual([]);
	});

	it('returns empty for an unknown journal rather than throwing', () => {
		expect(eligibleMembers([person()], 'nope')).toEqual([]);
	});
});

describe('missingDefaultWarning', () => {
	it('fires when no audience is the default', () => {
		expect(missingDefaultWarning([audience(), audience({ id: 'a2' })])).toBe(
			strings.audiences.defaultMissingWarning
		);
	});

	it('is silent when a default is set', () => {
		expect(missingDefaultWarning([audience({ is_default: true })])).toBeNull();
	});

	it('warns for a journal with no groups at all — the worst case, not an exempt one', () => {
		expect(missingDefaultWarning([])).toBe(strings.audiences.defaultMissingWarning);
	});
});

describe('defaultAudienceLabel', () => {
	it('labels only the default', () => {
		expect(defaultAudienceLabel(audience({ is_default: true }))).toBe(
			strings.audiences.defaultIsSet
		);
		expect(defaultAudienceLabel(audience())).toBe('');
	});
});

describe('memberSummary', () => {
	const people = [
		person({ id: 'p1', display_name: 'Ann' }),
		person({ id: 'p2', display_name: 'Bob' }),
		person({ id: 'p3', display_name: 'Cal' }),
		person({ id: 'p4', display_name: 'Dee' })
	];

	it('reports an empty group', () => {
		expect(memberSummary(audience(), people)).toBe(strings.audiences.noMembers);
	});

	it('names a single member', () => {
		expect(memberSummary(audience({ member_ids: ['p1'] }), people)).toBe(
			strings.audiences.memberJust('Ann')
		);
	});

	it('names exactly two members', () => {
		expect(memberSummary(audience({ member_ids: ['p1', 'p2'] }), people)).toBe(
			strings.audiences.memberPair('Ann', 'Bob')
		);
	});

	it('uses the singular for exactly one other', () => {
		const summary = memberSummary(audience({ member_ids: ['p1', 'p2', 'p3'] }), people);

		expect(summary).toBe(strings.audiences.memberMany('Ann', 'Bob', 1));
		expect(summary).toContain('1 other');
		expect(summary).not.toContain('others');
	});

	it('summarises four as two named plus two others', () => {
		const summary = memberSummary(audience({ member_ids: ['p1', 'p2', 'p3', 'p4'] }), people);

		expect(summary).toBe(strings.audiences.memberMany('Ann', 'Bob', 2));
		expect(summary).toContain('2 others');
	});

	it('skips an id with no matching person rather than crashing', () => {
		const summary = memberSummary(audience({ member_ids: ['p1', 'ghost'] }), people);

		expect(summary).toBe(strings.audiences.memberJust('Ann'));
	});

	it('reports an empty group when every id is dangling', () => {
		expect(memberSummary(audience({ member_ids: ['ghost', 'phantom'] }), people)).toBe(
			strings.audiences.noMembers
		);
	});

	it('follows the stored member order, not the people order', () => {
		expect(memberSummary(audience({ member_ids: ['p2', 'p1'] }), people)).toBe(
			strings.audiences.memberPair('Bob', 'Ann')
		);
	});
});
