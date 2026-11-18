import type { AdminDevice, AdminLink, AdminPerson, PersonJournal } from '#lib/api/admin.ts';

/** Fixtures shared by the `people/*.test.ts` specs, one file per concern of `#lib/admin/people.ts`. */

export function person(overrides: Partial<AdminPerson> = {}): AdminPerson {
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

export function journal(overrides: Partial<PersonJournal> = {}): PersonJournal {
	return {
		journal_id: 'j1',
		journal_title: "Grandma's journal",
		journaler_display_name: 'Grandma',
		relation: 'writes',
		retired: false,
		...overrides
	};
}

export function link(overrides: Partial<AdminLink> = {}): AdminLink {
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

export function device(overrides: Partial<AdminDevice> = {}): AdminDevice {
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
