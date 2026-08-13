import { describe, expect, it } from 'vitest';
import { ELDER_SCREENS, SCREENS, type Screen } from './screens';

/**
 * Boundary/invariant coverage for the SCREENS inventory itself.
 *
 * `ux-rules.spec.ts`'s `walkElderScreens` does `pages[screen.persona as 'public' | 'journaler' |
 * 'viewer']` — an `as` cast, not a type guard. `ElderPages` has no `steward` member, so a
 * `SCREENS` entry with `persona: 'steward'` and `elderFacing: true` would compile cleanly (the
 * `Persona` union permits it) and then throw `Cannot read properties of undefined` at runtime,
 * mid-sweep, the first time a suite actually reaches it — no such entry exists today, but nothing
 * stops one being added later. These tests fail fast and by name instead, at the data level,
 * rather than waiting for that sweep to trip over it.
 */
describe('SCREENS', () => {
	it('has no elder-facing steward screen — walkElderScreens has no page for one', () => {
		const offenders = SCREENS.filter(
			(screen) => screen.persona === 'steward' && screen.elderFacing
		).map((screen) => screen.id);
		expect(offenders).toEqual([]);
	});

	it('gives every non-dynamic screen a non-empty ready testid', () => {
		// Only `root` and `join` may have an empty `ready` — both redirect or wait on a live
		// claim token before anything settles, and both are `dynamic`. A non-dynamic screen with
		// an empty `ready` would make `walkElderScreens`' `getByTestId('')` select everything.
		const offenders = SCREENS.filter((screen) => !screen.dynamic && screen.ready === '').map(
			(screen) => screen.id
		);
		expect(offenders).toEqual([]);
	});

	it('has a unique id for every screen', () => {
		const ids = SCREENS.map((screen) => screen.id);
		expect(ids.length).toBe(new Set(ids).size);
	});

	it('has a unique path for every non-dynamic screen', () => {
		// Dynamic routes legitimately share a literal path shape only when parameterised
		// (`[id]`), and none of this app's routes currently collide even there — but two
		// non-dynamic screens sharing one literal path is unambiguously a copy-paste mistake:
		// one of them can never be the one `walkElderScreens` actually reaches.
		const paths = SCREENS.filter((screen) => !screen.dynamic).map((screen) => screen.path);
		expect(paths.length).toBe(new Set(paths).size);
	});

	it('keeps ELDER_SCREENS as exactly the elderFacing subset of SCREENS', () => {
		const expected = SCREENS.filter((screen) => screen.elderFacing).map((screen) => screen.id);
		expect(ELDER_SCREENS.map((screen) => screen.id)).toEqual(expected);
	});

	it.each(['public', 'journaler', 'viewer', 'steward'] as const)(
		'has at least one screen for persona %s',
		(persona) => {
			// Not a tautology: this is what stops a future refactor from quietly deleting every
			// screen for a persona (e.g. all `steward` rows) without a single test noticing —
			// `ELDER_SCREENS`-only checks would stay green throughout since none of today's
			// admin screens are elder-facing.
			const matches = SCREENS.filter((screen: Screen) => screen.persona === persona);
			expect(matches.length).toBeGreaterThan(0);
		}
	);
});
