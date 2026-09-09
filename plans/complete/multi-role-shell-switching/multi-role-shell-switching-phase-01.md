# Plan: Landing honours the claim link's purpose

## Phase Context

Phase 1 of 2. Nothing precedes it. This phase makes the destination of a redeemed claim link
follow **what the link was for**, which the backend already tells us and the frontend currently
discards. Phase 2 then builds the switcher on the surface table this phase exports.

Sized for one `/implement-plan` session; if interrupted, re-run `/implement-plan` — it resumes
from its checkpoint. The strategy index is
`plans/multi-role-shell-switching/strategy-multi-role-shell-switching.md`.

## Context

`backend/src/evertold/api/auth.py:487-496` derives `ClaimOut.role` from the link's purpose rather
than from `person.is_steward`, so a Steward redeeming a viewer **invite** link correctly gets
`role: "viewer"`, and `/join` correctly greets them as a Viewer. Then every terminal button on
that screen calls `goto(resolve('/'))`, and `/` hands off to `routeFromRoot` →
`landingRouteFor`, a *person-level* cascade whose `is_steward` leg outranks `has_grants`. The
link's purpose is thrown away at exactly the navigation that needed it, and the Steward lands in
`/admin`. Confirmed: `landingRouteFor({is_steward: true, has_own_journal: false, has_grants:
true})` returns `'/admin'`.

After this phase, a viewer invite lands you on `/feed`, a journaler claim link lands you on
`/home`, and a Steward's own device link still lands on `/admin` — each only when that surface
is one you can actually reach.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Surface → route + reachability table | `frontend/src/lib/session.ts:67-77` (`SURFACE_ROUTES`) |
| The facts a landing decision is made from | `frontend/src/lib/session.ts:53-65` (`LandingFacts`) |
| The decision itself | `frontend/src/lib/session.ts:96-106` (`landingRouteFor`) |
| Where `/` spends the decision | `frontend/src/routes/+layout.svelte:63-81` (`routeFromRoot`) |
| Post-claim re-entry to `/` | `frontend/src/routes/+layout.svelte:121-133` (`routeAfterClaim` + its effect) |
| The claim result shape | `frontend/src/lib/api/auth.ts` — `ClaimResult.role: 'steward' \| 'journaler' \| 'viewer'` |
| Existing landing tests to extend | `frontend/src/lib/session.test.ts:259-330` |
| Existing join-page test harness | `frontend/src/routes/join/joinPage.svelte.test.ts:20-33` (`claimResult()` factory, `$app/navigation` + `$lib/api/auth` mocks) |

## Approach

Add an optional **second parameter** to `landingRouteFor` — `intent?: Surface | null` — that
outranks `facts.default_surface` and is validated by the *same* `reachable` predicate already in
`SURFACE_ROUTES`. The existing rule is preserved verbatim: an override reorders legitimate
destinations, it never invents one. Putting the intent in a parameter rather than in
`LandingFacts` is deliberate — `LandingFacts` is also what `shell/guard.ts::applyDecision` passes
on *every* navigation, and a field there would let a stale claim intent steer an ordinary guard
redirect. `guardShell` therefore needs no change at all.

The intent survives the `/join` → `/` hop in a one-shot in-memory module store,
`$lib/boot/claimIntent.ts`. An SPA `goto` never reloads the page, so a module-level variable
survives it; `takeClaimIntent()` clears on read so it can steer exactly one landing. A query
param was rejected: it is forgeable by pasting a URL and it lingers in history.

Rejected outright: making `landingRouteFor`'s cascade check `has_grants` before `is_steward`.
That would break every pure Steward's landing, and the cascade is not what is wrong — discarding
the link's purpose is.

## Implementation Steps

**Model profile:** 1 opus · 4 sonnet · 0 haiku

### Step 1 — Export the surface vocabulary and add the intent parameter

**Model:** opus — the precedence and reachability interaction is the invariant the whole
feature rests on, and getting it wrong produces a redirect loop rather than a visible failure.

File: `C:\Users\localuser\dev\evertold\frontend\src\lib\session.ts`

This step is self-contained; everything you need is below.

The file currently contains, at line 25:

```ts
export type LandingRoute = '/admin' | '/home' | '/feed' | '/';
```

at lines 53-65 an exported `interface LandingFacts { is_steward: boolean; has_own_journal:
boolean; has_grants: boolean; default_surface?: 'admin' | 'journal' | 'feed' | null }`, at lines
67-77 a module-private table:

```ts
const SURFACE_ROUTES: Record<
	NonNullable<NonNullable<LandingFacts['default_surface']>>,
	{ route: LandingRoute; reachable: (facts: LandingFacts) => boolean }
> = {
	admin: { route: '/admin', reachable: (facts) => facts.is_steward },
	journal: { route: '/home', reachable: (facts) => facts.has_own_journal },
	feed: { route: '/feed', reachable: (facts) => facts.has_grants }
};
```

and at lines 96-106:

```ts
export function landingRouteFor(facts: LandingFacts): LandingRoute {
	const chosen = facts.default_surface ? SURFACE_ROUTES[facts.default_surface] : undefined;
	if (chosen !== undefined && chosen.reachable(facts)) return chosen.route;

	if (facts.is_steward) return '/admin';
	if (facts.has_own_journal) return '/home';
	return facts.has_grants ? '/feed' : '/';
}
```

Make four changes:

1. Add an exported named type immediately after `LandingRoute` (line 25), and use it in
   `LandingFacts.default_surface` and in `SURFACE_ROUTES`'s key so there is one spelling of the
   vocabulary rather than three:

   ```ts
   /** The three apps a person can hold. Named once here; `SURFACE_ROUTES` maps each to its
    *  route and to the fact that has to be true before it is a real destination. */
   export type Surface = 'admin' | 'journal' | 'feed';
   ```

   `LandingFacts.default_surface` becomes `default_surface?: Surface | null` — keep its existing
   doc comment and the `?`, both are load-bearing (the comment explains that an unreachable
   value means "work it out"; the `?` keeps un-migrated callers type-checking).

2. Change `SURFACE_ROUTES` from `const` to `export const`, and re-type its key as `Record<
   Surface, { route: LandingRoute; reachable: (facts: LandingFacts) => boolean }>`. Phase 2
   consumes it; do not copy it anywhere.

3. Give `landingRouteFor` the intent parameter, preserving its entire existing doc comment and
   appending the new paragraph below to it:

   ```ts
   export function landingRouteFor(facts: LandingFacts, intent?: Surface | null): LandingRoute {
   	// Intent first, then the family's stored choice, then the cascade — and each is put through
   	// the same `reachable` gate. Both are overrides of the same kind and neither may invent a
   	// destination; the only difference is scope, since an intent steers exactly one landing and
   	// `default_surface` steers every one.
   	const preferred = intent ?? facts.default_surface;
   	const chosen = preferred ? SURFACE_ROUTES[preferred] : undefined;
   	if (chosen !== undefined && chosen.reachable(facts)) return chosen.route;

   	if (facts.is_steward) return '/admin';
   	if (facts.has_own_journal) return '/home';
   	// `/` stays the answer for somebody with neither a journal nor a grant — a person a Steward
   	// created but has not yet given anything to see. Sending them to an empty feed would look
   	// broken; the root page at least explains itself.
   	return facts.has_grants ? '/feed' : '/';
   }
   ```

   Doc-comment paragraph to append, after the existing "An override reorders legitimate
   destinations; it never invents one." paragraph:

   > `intent` is what a single claim link was *for*, and it outranks `default_surface` for that
   > one landing only. A viewer invite link handed to a Steward has to open the journal it
   > invited them to, not the admin screen their standing preference names — the greeting on
   > `/join` has already told them that is where they are going. It is a parameter rather than a
   > field on `LandingFacts` on purpose: `shell/guard.ts::applyDecision` passes `LandingFacts` on
   > *every* navigation, and an intent living in there would steer ordinary guard redirects long
   > after the link that produced it was spent.

4. Leave `decideLandingRoute` (line 108) exactly as it is — it takes no intent, and `/login` has
   no link purpose to honour.

Do not touch `frontend/src/lib/shell/guard.ts`. Its `applyDecision` calls
`landingRouteFor(facts)` with one argument, which is correct and still compiles.

### Step 2 — The one-shot claim intent store

**Model:** sonnet — a small new module fully specified below.

File (new): `C:\Users\localuser\dev\evertold\frontend\src\lib\boot\claimIntent.ts`

```ts
import type { Surface } from '$lib/session';

/**
 * What the claim link just redeemed was *for*, held across exactly one navigation.
 *
 * `/join` ends with `goto('/')` and it is the root layout's `routeFromRoot` that picks the
 * destination, so the link's purpose has to cross a hop that carries no state of its own. A
 * module-level variable does carry it: `goto` is a client-side SPA navigation and never reloads
 * the page. A `?surface=` query parameter was the alternative and was rejected — it is forgeable
 * by pasting a URL, and it lingers in history after the link is spent.
 *
 * One-shot by construction: `take` clears as it reads, so an intent steers the landing that
 * follows its own claim and nothing after it. A hard refresh clears it too, which is the right
 * answer — a reloaded tab is no longer the moment the link was redeemed, and the person's
 * standing `default_surface` should take back over.
 *
 * Not persisted, deliberately: this is narrower than `CachedAuth.default_surface`, which *is*
 * persisted because it is the family's standing choice.
 */
const ROLE_SURFACES: Record<'steward' | 'journaler' | 'viewer', Surface> = {
	steward: 'admin',
	journaler: 'journal',
	viewer: 'feed'
};

let pending: Surface | null = null;

/** Remember what this claim link was for. Call immediately before navigating to `/`. */
export function rememberClaimIntent(role: 'steward' | 'journaler' | 'viewer'): void {
	pending = ROLE_SURFACES[role];
}

/** Read the pending intent and spend it. `null` when there is none. */
export function takeClaimIntent(): Surface | null {
	const intent = pending;
	pending = null;
	return intent;
}

/** Test seam only: forget any pending intent so each case starts clean. */
export function resetClaimIntent(): void {
	pending = null;
}
```

`ClaimResult` **is** exported from `frontend/src/lib/api/auth.ts:21-29` with
`role: 'steward' | 'journaler' | 'viewer'`, so use `ClaimResult['role']` rather than re-spelling
the union — one source of truth for the three link purposes. Add
`import type { ClaimResult } from '$lib/api/auth';` beside the `Surface` import (a type-only
import, so this module takes no runtime dependency on the API layer) and write the table and the
signature as:

```ts
const ROLE_SURFACES: Record<ClaimResult['role'], Surface> = { ... };

export function rememberClaimIntent(role: ClaimResult['role']): void { ... }
```

### Step 3 — `/join` remembers, `routeFromRoot` spends

**Model:** sonnet — two small, well-specified wiring edits.

File: `C:\Users\localuser\dev\evertold\frontend\src\routes\join\+page.svelte`

There are four navigations to `/`, and **all four** must record the intent first — the greeting
already told the person where they are going, and which button they press must not change it:

- line 53, inside `keepEmail()`, `await goto(resolve('/'))`
- line 69, the steward-phase `join-action` button
- line 83, the journaler-phase `join-action` button
- line 119, the viewer-phase `join-email-skip` button

Add the import:

```ts
import { rememberClaimIntent } from '$lib/boot/claimIntent';
```

Add one local helper in the `<script>` block, beside `keepEmail`, and route all four call sites
through it:

```svelte
	/**
	 * Leave for the app, carrying what this link was for. All four exits go through here: the
	 * greeting above has already named the destination, and which button somebody presses must
	 * not change it.
	 */
	async function leaveForApp(): Promise<void> {
		if (result !== null) rememberClaimIntent(result.role);
		await goto(resolve('/'));
	}
```

Then `keepEmail`'s final line becomes `await leaveForApp();`, and each of the three
`onclick={() => goto(resolve('/'))}` handlers becomes `onclick={leaveForApp}`. Leave the
`result !== null` guard in — every one of these buttons only renders inside a `phase === '…' &&
result` branch, so it is never null in practice, but the store must not be handed an intent
built from nothing.

File: `C:\Users\localuser\dev\evertold\frontend\src\routes\+layout.svelte`

Add the import:

```ts
import { takeClaimIntent } from '$lib/boot/claimIntent';
```

In `routeFromRoot` (line 63), spend the intent. The current body reads:

```ts
		const auth = await identity(status);
		if (auth === null) return;
		const to = landingRouteFor({
			is_steward: auth.is_steward,
			has_own_journal: auth.journal_id !== null,
			has_grants: auth.has_grants,
			default_surface: auth.default_surface
		});
```

Take the intent **before** `await identity(status)` and pass it as the second argument:

```ts
		// Taken before the await, not after: `routeFromRoot` is reachable from two effects (boot
		// and the post-claim re-entry) and the `landing` latch only serialises them, it does not
		// order them. Reading the one-shot store first means whichever call wins the latch is the
		// one that spends the intent, and the other finds it already gone.
		const intent = takeClaimIntent();
		const auth = await identity(status);
		if (auth === null) return;
		const to = landingRouteFor(
			{
				is_steward: auth.is_steward,
				has_own_journal: auth.journal_id !== null,
				has_grants: auth.has_grants,
				default_surface: auth.default_surface
			},
			intent
		);
```

Leave the `if (to !== '/')` guard, the `landing` latch and the `finally` block untouched.

### Step 4 — Tests for the landing decision and the intent store

**Model:** sonnet — spelled out in the Tests table; the existing files show the shape.

File: `C:\Users\localuser\dev\evertold\frontend\src\lib\session.test.ts` — add a new
`describe('landingRouteFor — the claim-link intent')` block after the existing
`describe('landingRouteFor — the default_surface override')` block (line 293). Import nothing
new beyond what the file already imports.

File (new):
`C:\Users\localuser\dev\evertold\frontend\src\lib\boot\claimIntent.test.ts` — a plain vitest file, no
fixtures, calling `resetClaimIntent()` in `beforeEach`.

File: `C:\Users\localuser\dev\evertold\frontend\src\routes\join\joinPage.svelte.test.ts` — extend the
existing file. It already mocks `$app/navigation` and `$lib/api/auth` and has a `claimResult()`
factory at lines 24-33. Add `vi.mock` is **not** needed for `$lib/boot/claimIntent` — assert
against the real store by importing `takeClaimIntent` and reading it after the click, which is
what proves the wiring rather than proving a mock was called.

See the Tests table for the exact cases.

### Step 5 — QA handoff

**Model:** sonnet — the handoff itself; the agent does the work.

Hand off to the `qa-boundary-tester` agent.

- **Files touched:** `frontend/src/lib/session.ts`, `frontend/src/lib/boot/claimIntent.ts`,
  `frontend/src/routes/join/+page.svelte`, `frontend/src/routes/+layout.svelte`.
- **Highest-risk areas:** the intent/`default_surface`/cascade precedence in `landingRouteFor`,
  including an intent naming a surface the person cannot reach (must fall through, never strand);
  the one-shot semantics of `takeClaimIntent` under the two effects in `+layout.svelte` that can
  both call `routeFromRoot`.
- **QA mode:** `unit`

## Tests

Shared fixtures: `frontend/src/routes/join/joinPage.svelte.test.ts`'s existing `claimResult()`
factory (lines 24-33). `session.test.ts` and `claimIntent.test.ts` need no fixture.

| Test name | Setup | Expected |
|---|---|---|
| `a viewer invite lands a Steward on the feed` (session.test.ts) | `landingRouteFor({ is_steward: true, has_own_journal: false, has_grants: true }, 'feed')` | `'/feed'` — this is the reported bug; it currently returns `'/admin'` |
| `a journaler claim lands a Steward on their own journal` | `landingRouteFor({ is_steward: true, has_own_journal: true, has_grants: false }, 'journal')` | `'/home'` |
| `an intent outranks the family's stored surface` | `landingRouteFor({ is_steward: true, has_own_journal: true, has_grants: true, default_surface: 'admin' }, 'feed')` | `'/feed'` |
| `an intent for a surface they cannot reach falls through to the cascade` | `landingRouteFor({ is_steward: true, has_own_journal: false, has_grants: false }, 'feed')` | `'/admin'` — an override never invents a destination; the guard would bounce them straight back |
| `an unreachable intent still yields to a reachable stored surface` | `landingRouteFor({ is_steward: true, has_own_journal: true, has_grants: false, default_surface: 'journal' }, 'feed')` | `'/home'` — the intent is discarded, not the whole override chain |
| `no intent leaves every existing landing unchanged` | `landingRouteFor(facts)` and `landingRouteFor(facts, null)` for each of the five fact combinations already covered at session.test.ts:259-291 | identical results in both call shapes — the parameter is additive |
| `an intent is spent by the first read` (claimIntent.test.ts) | `rememberClaimIntent('viewer')`, then `takeClaimIntent()` twice | `'feed'` then `null` |
| `each role maps to its own surface` | `rememberClaimIntent` with `'steward'`, `'journaler'`, `'viewer'`, taking after each | `'admin'`, `'journal'`, `'feed'` |
| `taking with nothing pending is null` | `resetClaimIntent()` then `takeClaimIntent()` | `null` — no throw |
| `a later intent replaces an unspent one` | `rememberClaimIntent('viewer')`, `rememberClaimIntent('journaler')`, `takeClaimIntent()` | `'journal'` |
| `the viewer greeting's action records a viewer intent` (joinPage) | `claim` resolves `claimResult({ role: 'viewer', journaler_name: 'Ruth' })`; click `join-email-skip` | `goto` called with `'/'` **and** `takeClaimIntent()` returns `'feed'` |
| `saving an email still records the intent` (joinPage) | same, but click `join-email-save` with `saveMyEmail` resolving | `takeClaimIntent()` returns `'feed'` — the email path must not lose it |
| `a failed email save still records the intent` (joinPage) | same, but `saveMyEmail` rejects | `takeClaimIntent()` returns `'feed'` — `keepEmail` swallows the error and leaves anyway |
| `the journaler action records a journal intent` (joinPage) | `claimResult({ role: 'journaler' })`; click `join-action` | `takeClaimIntent()` returns `'journal'` |
| `the steward action records an admin intent` (joinPage) | `claimResult({ role: 'steward' })`; click `join-action` | `takeClaimIntent()` returns `'admin'` |

## Verification

```
just check-fast
```

`just check-e2e-smoke e2e/viewer-landing.spec.ts e2e/multi-role.spec.ts` if `check-fast` is green
and you want the browser-level answer before phase 2 — the landing change is on the path both
specs exercise. Not required to close this phase.

No `just test-api-ops` (nothing under `scripts/`, `ops/`, `docker-compose*.yml` or deploy config
is touched) and no `just test-matrix-fast` (no shared layout, bottom bar, `app.css` or
`src/lib/shell/` change in this phase — phase 2 adds both).

Manual smoke: as the Steward, add yourself as a Viewer on a relative's journal and open the
invite link. You should land on `/feed`. Getting *back* to `/admin` still requires typing the
URL — that is phase 2's job, not a failure of this one.
