import { vi } from 'vitest';
import {
	fetchRemovalImpact,
	listDevices,
	listLinks,
	listPeople,
	listPersonGrants,
	removePerson,
	restorePerson,
	type AdminDevice,
	type AdminPerson,
	type IssuedLink,
	type PersonGrant
} from '#lib/api/admin.ts';
import { takeIssued } from '#lib/admin/issued.svelte.ts';

/**
 * Fixtures and the per-test reset shared by the `personPage/*.svelte.test.ts` specs. Every
 * spec mocks the modules imported above (see `./mocks.ts`), so these are those mocks.
 */

export function issuedLink(overrides: Partial<IssuedLink> = {}): IssuedLink {
	return {
		id: 'link-1',
		purpose: 'claim',
		url: 'https://example.com/join/abc123',
		expires_at: '2026-08-21T00:00:00Z',
		...overrides
	};
}

export function person(overrides: Partial<AdminPerson> = {}): AdminPerson {
	const role = overrides.role ?? 'journaler';
	const journalId = overrides.journal_id === undefined ? null : overrides.journal_id;
	// `journals` defaults from `role`/`journal_id` when not given explicitly, so a fixture built
	// the old way — naming only `role` and `journal_id` — still produces a person `writtenJournalId`
	// recognises as a writer, the same way `admin/grants.test.ts`'s fixture does.
	const displayName = overrides.display_name ?? 'Grandma';
	const journals =
		overrides.journals ??
		(role === 'journaler' && journalId
			? [
					{
						journal_id: journalId,
						journal_title: `${displayName}'s journal`,
						journaler_display_name: displayName,
						relation: 'writes' as const,
						retired: false
					}
				]
			: []);
	return {
		id: 'person-1',
		display_name: displayName,
		is_steward: false,
		email: 'grandma@example.com',
		roles: [role],
		role,
		journal_id: journalId,
		device_count: 0,
		latest_link_state: null,
		nudge: true,
		digest: true,
		answered: true,
		asked: true,
		journals,
		default_surface: null,
		removed_at: null,
		...overrides
	};
}

export function impact(overrides: Partial<import('#lib/api/admin.ts').RemovalImpact> = {}) {
	return {
		person_id: 'person-1',
		display_name: 'Grandma',
		writes_journal_id: null,
		writes_journal_title: null,
		entry_count: 0,
		reader_count: 0,
		reads_count: 0,
		device_count: 0,
		blocked: null as 'last_steward' | 'self' | null,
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

export function grant(overrides: Partial<PersonGrant> = {}): PersonGrant {
	return {
		journal_id: 'journal-2',
		journal_title: "Someone else's journal",
		journaler_display_name: 'Alan',
		journaler_person_id: 'person-2',
		...overrides
	};
}

export interface Deferred<T> {
	promise: Promise<T>;
	resolve: (value: T) => void;
	reject: (reason: unknown) => void;
}

/** Hand-controlled promise so a test can hold `grantJournal`/`revokeJournal` in flight and
 *  fire a second event before the first resolves — the only way to see whether the handler
 *  itself guards against re-entry, as opposed to the markup's `disabled={...}`, which a
 *  directly-dispatched event bypasses regardless of what the DOM currently shows. */
export function deferred<T>(): Deferred<T> {
	let resolve!: (value: T) => void;
	let reject!: (reason: unknown) => void;
	const promise = new Promise<T>((res, rej) => {
		resolve = res;
		reject = rej;
	});
	return { promise, resolve, reject };
}

/** Each spec's `beforeEach`: mocks cleared, and a page for one Journaler with nothing else. */
export function resetPersonPageMocks(): void {
	vi.clearAllMocks();
	vi.mocked(takeIssued).mockReturnValue(null);
	vi.mocked(listPeople).mockResolvedValue([person()]);
	vi.mocked(listLinks).mockResolvedValue([]);
	vi.mocked(listDevices).mockResolvedValue([]);
	vi.mocked(listPersonGrants).mockResolvedValue([]);
	vi.mocked(fetchRemovalImpact).mockResolvedValue(impact());
	vi.mocked(removePerson).mockResolvedValue(person());
	vi.mocked(restorePerson).mockResolvedValue(person());
}
