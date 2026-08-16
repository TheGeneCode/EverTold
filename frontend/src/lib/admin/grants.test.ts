import { describe, expect, it } from 'vitest';
import { grantableJournals } from './grants';
import type { AdminPerson, PersonGrant } from '$lib/api/admin';

function makePerson(overrides: Partial<AdminPerson> = {}): AdminPerson {
	return {
		id: 'person-1',
		display_name: 'Alan',
		is_steward: false,
		email: null,
		role: 'journaler',
		journal_id: 'journal-1',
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

function makeGrant(overrides: Partial<PersonGrant> = {}): PersonGrant {
	return {
		journal_id: 'journal-1',
		journal_title: "Someone's journal",
		journaler_display_name: 'Alan',
		journaler_person_id: 'person-1',
		...overrides
	};
}

describe('grantableJournals', () => {
	it("excludes the person's own journal", () => {
		const journaler = makePerson({
			id: 'j-1',
			display_name: 'Ruth',
			role: 'journaler',
			journal_id: 'journal-ruth'
		});

		const result = grantableJournals([journaler], journaler, []);

		expect(result).toEqual([]);
	});

	it('excludes journals already granted', () => {
		const a = makePerson({ id: 'a', display_name: 'Alan', journal_id: 'journal-a' });
		const b = makePerson({ id: 'b', display_name: 'Bea', journal_id: 'journal-b' });
		const viewer = makePerson({
			id: 'v',
			display_name: 'Viewer',
			role: 'viewer',
			journal_id: null
		});
		const grants = [makeGrant({ journal_id: 'journal-a', journaler_person_id: 'a' })];

		const result = grantableJournals([a, b, viewer], viewer, grants);

		expect(result).toEqual([{ journal_id: 'journal-b', journaler_display_name: 'Bea' }]);
	});

	it('excludes viewers that carry a journal_id', () => {
		const journaler = makePerson({ id: 'a', display_name: 'Alan', journal_id: 'journal-a' });
		const viewerWithJournalId = makePerson({
			id: 'w',
			display_name: 'Wendy',
			role: 'viewer',
			journal_id: 'journal-a'
		});
		const person = makePerson({
			id: 'p',
			display_name: 'Person',
			role: 'viewer',
			journal_id: null
		});

		const result = grantableJournals([journaler, viewerWithJournalId], person, []);

		expect(result).toEqual([{ journal_id: 'journal-a', journaler_display_name: 'Alan' }]);
	});

	it('sorts by journaler name', () => {
		const ruth = makePerson({ id: 'r', display_name: 'Ruth', journal_id: 'journal-ruth' });
		const alan = makePerson({ id: 'a', display_name: 'Alan', journal_id: 'journal-alan' });
		const person = makePerson({
			id: 'p',
			display_name: 'Person',
			role: 'viewer',
			journal_id: null
		});

		const result = grantableJournals([ruth, alan], person, []);

		expect(result.map((entry) => entry.journaler_display_name)).toEqual(['Alan', 'Ruth']);
	});

	it('returns [] when there is nothing to offer', () => {
		const person = makePerson({ id: 'p', display_name: 'Person', journal_id: 'journal-p' });

		const result = grantableJournals([person], person, []);

		expect(result).toEqual([]);
	});

	describe('rule combinations — a candidate hit by two exclusions at once', () => {
		it('excludes a candidate who is simultaneously self and a viewer carrying a journal_id', () => {
			// Hits rule (a) [self] and rule (c) [not-a-journaler] at once. If either rule were
			// implemented as a short-circuiting `||` chain that stopped after the first hit
			// rather than a flat `&&` of independent predicates, a bug in the *other* predicate
			// could go unnoticed by any single-rule test. A sibling only-one-rule-away candidate
			// proves the exclusion isn't accidentally over-broad either.
			const self = makePerson({
				id: 'p',
				display_name: 'Person',
				role: 'viewer',
				journal_id: 'journal-self'
			});
			const other = makePerson({ id: 'o', display_name: 'Other', journal_id: 'journal-other' });

			const result = grantableJournals([self, other], self, []);

			expect(result).toEqual([{ journal_id: 'journal-other', journaler_display_name: 'Other' }]);
		});

		it('excludes a viewer whose journal_id collides with an already-granted journal_id', () => {
			// Hits rule (c) [not-a-journaler] and rule (b) [already-held] at once — the viewer's
			// journal_id happens to equal a journal that is separately already granted via its
			// actual journaler. Confirms the held-set check doesn't accidentally treat this
			// viewer as "the same journal, already offered" and skip the role check, or vice
			// versa.
			const person = makePerson({
				id: 'p',
				display_name: 'Person',
				role: 'viewer',
				journal_id: null
			});
			const viewerCollision = makePerson({
				id: 'w',
				display_name: 'Wendy',
				role: 'viewer',
				journal_id: 'journal-a'
			});
			const journalerA = makePerson({ id: 'a', display_name: 'Alan', journal_id: 'journal-a' });
			const grants = [makeGrant({ journal_id: 'journal-a', journaler_person_id: 'a' })];

			const result = grantableJournals([viewerCollision, journalerA], person, grants);

			expect(result).toEqual([]);
		});

		it('excludes a journaler who is both self and already granted (defensive — should not occur in valid data)', () => {
			// Hits rule (a) [self] and rule (b) [already-held] at once.
			const self = makePerson({
				id: 'p',
				display_name: 'Person',
				role: 'journaler',
				journal_id: 'journal-p'
			});
			const grants = [makeGrant({ journal_id: 'journal-p', journaler_person_id: 'p' })];

			const result = grantableJournals([self], self, grants);

			expect(result).toEqual([]);
		});

		it('excludes a journaler with a null journal_id despite the journaler role (defensive — should not occur in valid data)', () => {
			// Hits rule (c)'s journal_id-null clause even though the role clause of the same
			// rule would pass. Confirms the two halves of rule (c) are ANDed, not treated as one
			// role check that skips the null guard.
			const brokenJournaler = makePerson({
				id: 'b',
				display_name: 'Broken',
				role: 'journaler',
				journal_id: null
			});
			const person = makePerson({
				id: 'p',
				display_name: 'Person',
				role: 'viewer',
				journal_id: null
			});

			const result = grantableJournals([brokenJournaler], person, []);

			expect(result).toEqual([]);
		});

		it('excludes self and already-granted independently, without one exclusion leaking onto an unrelated candidate', () => {
			const self = makePerson({ id: 'p', display_name: 'Person', journal_id: 'journal-p' });
			const grantedOther = makePerson({ id: 'g', display_name: 'Grant', journal_id: 'journal-g' });
			const openOther = makePerson({ id: 'o', display_name: 'Open', journal_id: 'journal-o' });
			const grants = [makeGrant({ journal_id: 'journal-g', journaler_person_id: 'g' })];

			const result = grantableJournals([self, grantedOther, openOther], self, grants);

			expect(result).toEqual([{ journal_id: 'journal-o', journaler_display_name: 'Open' }]);
		});
	});
});
