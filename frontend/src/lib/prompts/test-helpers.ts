import type { LifeFact, LifeFactStatus, Relation } from '#lib/api/facts.ts';

/**
 * A minimal `LifeFact` for the engine tests. Defaults are the ordinary case — confirmed, live,
 * no years — so every spec states only the field it is actually about.
 */
export function fact(overrides: Partial<LifeFact> & Pick<LifeFact, 'id' | 'name'>): LifeFact {
	return {
		journal_id: 'journal-1',
		kind: 'person',
		role: null,
		relation: null,
		birth_year: null,
		death_year: null,
		start_year: null,
		end_year: null,
		details: {},
		status: 'confirmed' satisfies LifeFactStatus,
		suggested_by_person_id: null,
		created_at: '2026-01-01T00:00:00Z',
		updated_at: '2026-01-01T00:00:00Z',
		deleted_at: null,
		rev: 1,
		...overrides
	};
}

/** The journal owner. `role: 'self'` is what makes `{name}` and the year functions resolve. */
export function self(name: string, birthYear: number | null = null): LifeFact {
	return fact({ id: 'fact-self', name, role: 'self', birth_year: birthYear });
}

export function hometown(name: string): LifeFact {
	return fact({ id: 'fact-hometown', name, role: 'hometown', kind: 'place' });
}

export function member(
	id: string,
	name: string,
	relation: Relation,
	birthYear: number | null = null
): LifeFact {
	return fact({ id, name, relation, birth_year: birthYear });
}
