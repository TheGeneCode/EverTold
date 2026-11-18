import { describe, expect, it } from 'vitest';
import { hasLiveDevice, promotionDelivery, promotionExplain } from './promotion';
import type { AdminDevice, AdminPerson } from '#lib/api/admin.ts';

function makePerson(overrides: Partial<AdminPerson> = {}): AdminPerson {
	return {
		id: 'p-1',
		display_name: 'Ruth',
		is_steward: false,
		email: null,
		roles: ['viewer'],
		role: 'viewer',
		journal_id: null,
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

function makeDevice(overrides: Partial<AdminDevice> = {}): AdminDevice {
	return {
		id: 'device-1',
		label: 'iPhone',
		created_at: '2026-08-01T00:00:00Z',
		last_seen_at: '2026-08-20T00:00:00Z',
		revoked_at: null,
		is_current: false,
		...overrides
	};
}

/**
 * Mirrors `people/service.py::has_live_device`'s own boundary matrix — this is the frontend
 * half of a parity contract the docstrings on both sides call out by name, so the shapes that
 * exercise the backend's `EXISTS`-not-`ALL` semantics get the same coverage here.
 */
describe('hasLiveDevice', () => {
	it('is false with no devices at all', () => {
		expect(hasLiveDevice([])).toBe(false);
	});

	it('is false when every device is revoked', () => {
		expect(hasLiveDevice([makeDevice({ revoked_at: '2026-08-10T00:00:00Z' })])).toBe(false);
	});

	it('is true when one live device sits among several revoked ones', () => {
		// EXISTS-shaped, not ALL-shaped: two "old phones" plus one live device must still read
		// as reachable.
		const devices = [
			makeDevice({ id: 'd-1', revoked_at: '2026-08-01T00:00:00Z' }),
			makeDevice({ id: 'd-2', revoked_at: '2026-08-05T00:00:00Z' }),
			makeDevice({ id: 'd-3', revoked_at: null })
		];

		expect(hasLiveDevice(devices)).toBe(true);
	});

	it('is true for a device with an ancient last_seen_at that was never revoked', () => {
		// The exact boundary the backend docstring names: staleness is not revocation.
		expect(
			hasLiveDevice([makeDevice({ last_seen_at: '2020-01-01T00:00:00Z', revoked_at: null })])
		).toBe(true);
	});
});

/**
 * The control this copy sits under is offered to anyone who doesn't write a journal yet, which
 * is three different people. Before this phase there was one sentence — the Steward's — shown
 * to all of them, so a Viewer was told they "look after everyone else here".
 */
describe('promotionExplain', () => {
	it("names the Steward's job for a Steward", () => {
		expect(promotionExplain(makePerson({ roles: ['steward'], role: 'steward' }))).toContain(
			'looks after everyone else'
		);
	});

	it('names reading for a Viewer', () => {
		expect(promotionExplain(makePerson({ roles: ['viewer'] }))).toContain(
			"reads other people's journals"
		);
	});

	it('Steward wins when they are both', () => {
		// Both legs are true of this person, so the branch order is the whole decision rather
		// than an implementation detail: looking after the family is the more defining thing
		// about them on this screen.
		const both = makePerson({ roles: ['viewer', 'steward'], is_steward: true });

		expect(promotionExplain(both)).toContain('looks after everyone else');
		expect(promotionExplain(both)).not.toContain("reads other people's journals");
	});

	it('says so when they hold nothing yet', () => {
		expect(promotionExplain(makePerson({ roles: [] }))).toContain(
			"isn't reading or writing anything here yet"
		);
	});

	it('Steward still wins holding all three roles, even though the control gates on !writesAJournal', () => {
		// `promotionExplain` takes `AdminPerson` directly with no gate of its own — the caller
		// (`+page.svelte`) is what hides this control once `writesAJournal` is true. A person
		// holding steward+journaler+viewer shouldn't reach this in the running app, but the
		// function has no way to know that, so it must still resolve deterministically rather
		// than assume the caller's gate always holds.
		const all = makePerson({ roles: ['journaler', 'viewer', 'steward'], is_steward: true });

		expect(promotionExplain(all)).toContain('looks after everyone else');
	});

	it('falls through to the reader branch for journaler+viewer with no steward role (documents current, unreachable-in-app behaviour)', () => {
		// Same caveat as above: `journaler` isn't checked by this function at all, so this
		// combination silently reads as "a Viewer" rather than "already writes". Harmless only
		// because `+page.svelte` never renders the control once `writesAJournal` is true.
		const combo = makePerson({ roles: ['journaler', 'viewer'] });

		expect(promotionExplain(combo)).toContain("reads other people's journals");
	});
});

/**
 * Said *before* the Steward taps, because either outcome is a surprise after the fact: a link
 * appearing for somebody who needs none, or no link appearing for somebody who does.
 */
describe('promotionDelivery', () => {
	it('promises no link when a device is live', () => {
		expect(promotionDelivery(makePerson(), [makeDevice({ revoked_at: null })])).toContain(
			'nothing for you to send'
		);
	});

	it('promises a link when every device is revoked', () => {
		// The mirror of `has_live_device`'s `revoked_at IS NULL`: a revoked session is not a way
		// in, so this person still needs the link.
		expect(
			promotionDelivery(makePerson(), [makeDevice({ revoked_at: '2026-08-10T00:00:00Z' })])
		).toContain('comes with a link');
	});

	it('promises a link when there are no devices at all', () => {
		expect(promotionDelivery(makePerson(), [])).toContain('comes with a link');
	});
});
