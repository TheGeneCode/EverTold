import { describe, expect, it } from 'vitest';
import { factsFrom, otherSurfaces } from './surfaces';

describe('otherSurfaces', () => {
	it('offers nothing to a person on one surface', () => {
		expect(
			otherSurfaces('admin', { is_steward: true, has_own_journal: false, has_grants: false })
		).toEqual([]);
	});

	it('offers every surface a person holds except the one they are on', () => {
		expect(
			otherSurfaces('admin', { is_steward: true, has_own_journal: true, has_grants: true })
		).toEqual([
			{ surface: 'journal', route: '/home' },
			{ surface: 'feed', route: '/feed' }
		]);
	});

	it('does not offer an omitted surface even when held', () => {
		const facts = { is_steward: true, has_own_journal: true, has_grants: true };
		expect(otherSurfaces('journal', facts, ['feed'])).toEqual([
			{ surface: 'admin', route: '/admin' }
		]);
	});

	it('never offers a surface the person cannot reach', () => {
		expect(
			otherSurfaces('feed', { is_steward: false, has_own_journal: false, has_grants: true })
		).toEqual([]);
	});

	it('keeps a fixed order regardless of which surface you are on', () => {
		const allThree = { is_steward: true, has_own_journal: true, has_grants: true };
		expect(otherSurfaces('feed', allThree).map((link) => link.surface)).toEqual([
			'journal',
			'admin'
		]);
		expect(otherSurfaces('admin', allThree).map((link) => link.surface)).toEqual([
			'journal',
			'feed'
		]);
	});
});

describe('factsFrom', () => {
	it('offers nothing when the facts are unknown', () => {
		expect(factsFrom(null)).toBeNull();
	});

	it('projects a cached session into LandingFacts', () => {
		expect(factsFrom({ is_steward: true, journal_id: 'j1', has_grants: false })).toEqual({
			is_steward: true,
			has_own_journal: true,
			has_grants: false
		});
	});
});
