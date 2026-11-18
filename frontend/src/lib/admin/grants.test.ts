import { describe, expect, it } from 'vitest';
import { grantableJournals } from './grants';
import type { AdminPerson, PersonGrant, PersonJournal } from '#lib/api/admin.ts';

/**
 * `journals` defaults from `role`/`journal_id` when not given explicitly, so every existing
 * "journaler with a journal_id" fixture keeps meaning what it always meant — a person who
 * *writes* that journal — without every call site having to spell out the relation by hand.
 * A `role: 'viewer'` fixture gets no such default: `journal_id` on a viewer was always their
 * *invitation*, never something to derive a `writes` entry from, and that gap is exactly the
 * bug `grantableJournals` used to have.
 */
function makePerson(overrides: Partial<AdminPerson> = {}): AdminPerson {
	const role = overrides.role ?? 'journaler';
	const journalId = overrides.journal_id === undefined ? 'journal-1' : overrides.journal_id;
	const displayName = overrides.display_name ?? 'Alan';
	const journals: PersonJournal[] =
		overrides.journals ??
		(role === 'journaler' && journalId
			? [
					{
						journal_id: journalId,
						journal_title: `${displayName}'s journal`,
						journaler_display_name: displayName,
						relation: 'writes',
						retired: false
					}
				]
			: []);
	return {
		id: 'person-1',
		display_name: displayName,
		is_steward: false,
		email: null,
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

	it("offers a Steward-who-writes' journal — the regression this phase closes", () => {
		const stewardWriter = makePerson({
			id: 's',
			display_name: 'Sam',
			is_steward: true,
			role: 'steward',
			journal_id: null,
			journals: [
				{
					journal_id: 'journal-s',
					journal_title: "Sam's journal",
					journaler_display_name: 'Sam',
					relation: 'writes',
					retired: false
				}
			]
		});
		const person = makePerson({
			id: 'p',
			display_name: 'Person',
			role: 'viewer',
			journal_id: null
		});

		const result = grantableJournals([stewardWriter], person, []);

		expect(result).toEqual([{ journal_id: 'journal-s', journaler_display_name: 'Sam' }]);
	});

	it("excludes a removed person's journal", () => {
		const removedJournaler = makePerson({
			id: 'r',
			display_name: 'Removed',
			journal_id: 'journal-r',
			removed_at: '2026-01-01T00:00:00Z'
		});
		const person = makePerson({
			id: 'p',
			display_name: 'Person',
			role: 'viewer',
			journal_id: null
		});

		const result = grantableJournals([removedJournaler], person, []);

		expect(result).toEqual([]);
	});

	it("still excludes a Viewer's invitation", () => {
		const viewerInvitation = makePerson({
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

		const result = grantableJournals([viewerInvitation], person, []);

		expect(result).toEqual([]);
	});

	describe('journals: [] overriding a stale legacy journal_id', () => {
		// Risk area 2 from the phase 4 handoff: `writtenJournalId` reads `journals`, never
		// `journal_id` directly. A candidate carrying a non-null legacy `journal_id` but an
		// explicit empty `journals` array (the shape a partially-migrated/legacy response could
		// send, as opposed to `makePerson`'s default which *derives* `journals` from
		// `journal_id`) must still be excluded — `written` comes back null regardless of what
		// `journal_id` says.
		it('excludes a candidate with a non-null journal_id but an explicitly empty journals array', () => {
			const staleShape = makePerson({
				id: 'stale',
				display_name: 'Stale',
				role: 'journaler',
				journal_id: 'journal-stale',
				journals: []
			});
			const person = makePerson({
				id: 'p',
				display_name: 'Person',
				role: 'viewer',
				journal_id: null
			});

			const result = grantableJournals([staleShape, person], person, []);

			expect(result).toEqual([]);
		});

		it('stays excluded even when the stale candidate is not the viewer themself and nothing is held', () => {
			// Same shape as above, but proves the exclusion is `written === null`, not an
			// accidental match against the `self`/`held` checks — neither applies here.
			const staleShape = makePerson({
				id: 'stale',
				display_name: 'Stale',
				role: 'journaler',
				journal_id: 'journal-stale',
				journals: []
			});
			const bystander = makePerson({
				id: 'b',
				display_name: 'Bystander',
				role: 'viewer',
				journal_id: null
			});
			const other = makePerson({ id: 'o', display_name: 'Other', journal_id: 'journal-other' });

			const result = grantableJournals([staleShape, other], bystander, []);

			expect(result).toEqual([{ journal_id: 'journal-other', journaler_display_name: 'Other' }]);
		});
	});

	it('does not de-duplicate the same person appearing twice in `people` (documents current behaviour)', () => {
		// Not a regression from this phase — `grantableJournals` has never keyed by `candidate.id`
		// — but the handoff flagged it as worth confirming rather than assuming. A duplicate
		// entry in `people` (e.g. a stale re-fetch racing a fresh one) produces a duplicate
		// grantable option rather than being collapsed.
		const journaler = makePerson({ id: 'a', display_name: 'Alan', journal_id: 'journal-a' });
		const person = makePerson({
			id: 'p',
			display_name: 'Person',
			role: 'viewer',
			journal_id: null
		});

		const result = grantableJournals([journaler, journaler], person, []);

		expect(result).toEqual([
			{ journal_id: 'journal-a', journaler_display_name: 'Alan' },
			{ journal_id: 'journal-a', journaler_display_name: 'Alan' }
		]);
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
