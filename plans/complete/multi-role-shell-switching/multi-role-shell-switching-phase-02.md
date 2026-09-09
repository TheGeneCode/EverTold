# Plan: One switcher, every shell

## Phase Context

Phase 2 of 2. Phase 1 named the surface vocabulary (`Surface`), exported `SURFACE_ROUTES` from
`$lib/session`, and made a redeemed claim link land you where the link was for. This phase makes
every shell you hold reach every other shell you hold, from one component — closing the
`/admin` dead end and removing the ad-hoc asymmetry that produced it.

Run after `multi-role-shell-switching-phase-01.md` is complete and green. Sized for one
`/implement-plan` session; if interrupted, re-run `/implement-plan` — it resumes from its
checkpoint. The strategy index is
`plans/multi-role-shell-switching/strategy-multi-role-shell-switching.md`.

## Context

Cross-shell navigation was built one shell at a time and is asymmetric as a result. The
Journaler shell links out to `/admin` (header, when `is_steward`) and `/feed` (bottom tab, when
`has_grants`). The Viewer shell links out to `/home` only, and nowhere else. The admin shell
(`routes/admin/+layout.svelte:37-73`) links out **nowhere at all** — People, Groups, Install,
Email, Backups, Sign out, and nothing else. So a Steward who is also a Viewer but writes no
journal of their own can reach neither shell from the other, and a Steward who also writes can
get out of `/home` but never out of `/admin`. UX-PRINCIPLES §7: a screen must never be a dead
end.

After this phase there is one `ShellSwitch` component, driven by one pure function over facts
already in `authState`, rendered in all three shell headers.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Surface vocabulary and the route/reachability table | `frontend/src/lib/session.ts` — `Surface`, `SURFACE_ROUTES`, `LandingFacts` (all exported by phase 1) |
| Reactive session facts | `frontend/src/lib/boot/authState.svelte.ts:29-35` — `authState.current: CachedAuth \| null` |
| The cached-session shape | `frontend/src/lib/sync/session.ts:7-29` — `CachedAuth` (`journal_id`, `is_steward`, `has_grants`, `default_surface`) |
| Where `CachedAuth` is built from the wire | `frontend/src/lib/boot/identity.ts:16-49` — the object literal inside `identity()` |
| Exact header cross-link markup to adopt | `frontend/src/routes/(journaler)/+layout.svelte:144-155` |
| The header that must keep wrapping | `frontend/src/routes/(journaler)/+layout.svelte:134-137` and `(viewer)/+layout.svelte:174-177` — `flex-wrap` + `use:stickyHeader`, both with comments explaining why |
| Central-copy guard (dictates where the component lives) | `frontend/src/lib/strings.hardcoded.test.ts:18-21` — globs `routes/**/*.svelte` and `lib/components/**/*.svelte` only |
| Shell-test harness to copy | `frontend/src/lib/viewer/viewerShell.svelte.test.ts:24-77` |
| Login's already-fetched facts | `frontend/src/routes/login/+page.svelte:18-49` — has `person` and `journals` in hand, publishes neither |

## Approach

One pure module, `$lib/shell/surfaces.ts`, answers "which surfaces does this person hold, other
than the one they are on" by reading `SURFACE_ROUTES`'s existing `reachable` predicates — no
second copy of who-can-reach-what. One component, `$lib/components/ShellSwitch.svelte`, renders
that list as worded header links using the markup the Journaler shell already uses. All three
shell headers render it; the two existing one-off links are deleted in the process, so the
switcher replaces affordances rather than adding to them.

The component lives under `lib/components/` rather than `lib/shell/` for a concrete reason:
`strings.hardcoded.test.ts` only globs `routes/**` and `lib/components/**`, so a `.svelte` file
under `lib/shell/` would silently escape the central-copy guard. The pure table has no copy in
it and stays beside `guard.ts`.

The switcher is a header control, never a sixth bottom tab —
`docs/UX-AUDIT.md` finding #2 records that the bar already reflows at 200% font scale with its
four-plus-one tabs. The Journaler keeps its Family tab and passes `omit={['feed']}` so `/feed`
is not offered twice in one viewport (UX-PRINCIPLES §19).

One gap has to close for any of this to render: `shell/guard.ts:34-37` documents that `/login`
hands off to `/admin` via `adoptIdentity` alone, never through `identity()`, so `authState` is
empty on a Steward's first admin screen. `login/+page.svelte` already fetches `person` and
`journals` for its own landing decision — it just discards them. Publishing them through a
helper extracted from `identity()` costs no extra request and closes the gap at its source.

## Implementation Steps

**Model profile:** 1 opus · 5 sonnet · 1 haiku

### Step 1 — The pure surface list

**Model:** sonnet — a small pure module, fully specified.

File (new): `C:\Users\localuser\dev\evertold\frontend\src\lib\shell\surfaces.ts`

```ts
import { SURFACE_ROUTES, type LandingFacts, type LandingRoute, type Surface } from '$lib/session';

/** One offer in the switcher: where it goes, and which surface it is. */
export interface SurfaceLink {
	surface: Surface;
	route: LandingRoute;
}

/**
 * Fixed order, so the switcher never reorders itself between screens (UX-PRINCIPLES §10). It
 * reads outward from the person: their own writing first, then what they read, then what they
 * look after.
 */
const ORDER: readonly Surface[] = ['journal', 'feed', 'admin'];

/**
 * The surfaces this person can actually reach, other than the one they are on.
 *
 * Reachability is `SURFACE_ROUTES`'s own `reachable` predicate — the same one that decides
 * whether a stored `default_surface` is a real destination, and the same one behind the shell
 * guards' answer. One table: a switcher that offered a shell whose guard bounces the person
 * straight back would be the redirect loop `session.ts` already warns about, arrived at from
 * the other direction.
 *
 * `omit` names surfaces the calling shell already reaches by another route — the Journaler's
 * Family bottom tab is the only one today. Two controls to the same place in one viewport is
 * clutter (§19), and the tab is the elder-facing one, so the header yields to it.
 */
export function otherSurfaces(
	current: Surface,
	facts: LandingFacts,
	omit: readonly Surface[] = []
): SurfaceLink[] {
	return ORDER.filter(
		(surface) =>
			surface !== current && !omit.includes(surface) && SURFACE_ROUTES[surface].reachable(facts)
	).map((surface) => ({ surface, route: SURFACE_ROUTES[surface].route }));
}

/**
 * `LandingFacts` from a cached session, or `null` when we do not yet know who this is.
 *
 * Kept here rather than at each call site because all three shells need the same three-field
 * projection, and `CachedAuth.journal_id` → `has_own_journal` is exactly the conversion that
 * was hand-written in four places before this.
 */
export function factsFrom(
	auth: { is_steward: boolean; journal_id: string | null; has_grants: boolean } | null
): LandingFacts | null {
	if (auth === null) return null;
	return {
		is_steward: auth.is_steward,
		has_own_journal: auth.journal_id !== null,
		has_grants: auth.has_grants
	};
}
```

`default_surface` is deliberately absent from `factsFrom`'s result: nothing in `otherSurfaces`
consults it, and a landing *preference* has no bearing on which doors exist.

### Step 2 — The switcher component

**Model:** sonnet — markup copied from an existing, named cross-link.

File (new): `C:\Users\localuser\dev\evertold\frontend\src\lib\components\ShellSwitch.svelte`

```svelte
<script lang="ts">
	import { resolve } from '$app/paths';
	import { authState } from '$lib/boot/authState.svelte';
	import type { Surface } from '$lib/session';
	import { factsFrom, otherSurfaces } from '$lib/shell/surfaces';
	import { strings } from '$lib/strings';

	/**
	 * Worded links to every other app this person holds — the one control for it, in all three
	 * shells (UX-PRINCIPLES §7: never a dead end; §22: worded, ≥48px, no hamburger).
	 *
	 * A header control, never a sixth bottom tab: the bar already carries four tabs and a
	 * conditional fifth, and a sixth reflows at 200% font scale (docs/UX-AUDIT.md finding #2).
	 * Both headers that host it are `flex-wrap` for exactly that reason.
	 *
	 * Derived from `authState` rather than copied at mount, so a grant given or a journal
	 * received while the app is open appears on the next foreground with no relaunch
	 * (`$lib/boot/identity.ts::refreshIdentity`). Renders nothing at all when the person holds
	 * only this one surface, which is every ordinary Journaler, Viewer and Steward.
	 */
	let { current, omit = [] }: { current: Surface; omit?: readonly Surface[] } = $props();

	const links = $derived.by(() => {
		const facts = factsFrom(authState.current);
		return facts === null ? [] : otherSurfaces(current, facts, omit);
	});
</script>

{#each links as link (link.surface)}
	<a
		class="flex min-h-touch items-center rounded-xl border border-neutral-400 px-4"
		href={resolve(link.route)}
		data-testid="shell-switch-{link.surface}"
	>
		{strings.shellSwitch[link.surface]}
	</a>
{/each}
```

Two constraints on this file, both checked by existing tests:

- `resolve(link.route)` — `link.route` is a `LandingRoute`, whose `'/'` member is never produced
  by `otherSurfaces` (it only ever maps the three real surfaces). If SvelteKit's `resolve`
  typing objects to the union, narrow with a `satisfies` on `SURFACE_ROUTES` rather than casting
  away the type.
- The copy comes from `strings`, never a literal — `strings.hardcoded.test.ts` globs
  `lib/components/**/*.svelte` and will fail otherwise. That is why the file is here and not
  under `lib/shell/`.

### Step 3 — Copy

**Model:** sonnet — small, and the wording is product copy rather than mechanical.

File: `C:\Users\localuser\dev\evertold\frontend\src\lib\strings.ts`

Add a `shellSwitch` section. Place it immediately after the `nav` section (line 449-455) so the
shell-chrome copy sits together, and key it by `Surface` so the component indexes it directly:

```ts
	// The one switcher's labels, keyed by surface. Each one names a *place*, not an action, and
	// each is the same word wherever it appears — a door that renames itself between screens is
	// a different door every time (UX-PRINCIPLES §10). `journal` and `admin` keep the exact
	// wording the two one-off links they replace already used, so nothing an elder had learned
	// changes underneath them.
	shellSwitch: {
		journal: 'My Journal',
		feed: 'Family',
		admin: 'Look after the family'
	},
```

Then delete the two now-unused entries their links took: `journaler.backToAdmin` (line 457) and
`viewer.backToOwn` (line 559). `strings.copy.test.ts` and `strings.hardcoded.test.ts` both run in
`check-fast`; if either asserts on those keys, update the assertion to the new key rather than
keeping a dead entry.

`feed: 'Family'` matches the Journaler's existing Family tab (`journaler.tabFamily`, line 469)
deliberately — the same destination must not have two names.

### Step 4 — Render it in all three shells

**Model:** opus — three headers with different existing structure, an established elder-facing
affordance being replaced in each, and the layout constraints (`flex-wrap`, `stickyHeader`, the
bottom bar's reserved space) are exactly where a careless edit causes the 200%-font-scale
overflow `docs/UX-AUDIT.md` finding #2 records. This step is self-contained; every path,
import and constraint it needs is stated here.

The component is `$lib/components/ShellSwitch.svelte` (Step 2). Its props are
`current: Surface` (required) and `omit?: readonly Surface[]`. It renders zero or more `<a>`
elements and **nothing else** — no wrapper — so it must be placed directly inside the flex row
that should lay its links out.

**(a) `C:\Users\localuser\dev\evertold\frontend\src\routes\(journaler)\+layout.svelte`**

Delete the entire `{#if isSteward} … {/if}` block at lines 144-155 (the
`data-testid="journaler-back-to-admin"` link and its explanatory comment) and put in its place,
as the first child of the header's flex row, immediately before the `/find` link:

```svelte
		<ShellSwitch current="journal" omit={['feed']} />
```

Add `import ShellSwitch from '$lib/components/ShellSwitch.svelte';` to the script block.
`omit={['feed']}` is required: the Family bottom tab at line 325 already goes there, and it
stays. Then delete the now-unused `isSteward` derived state at line 55 (`const isSteward =
$derived(authState.current?.is_steward ?? false);`) **only if** nothing else in the file reads
it — grep the file first; if the settings sheet or a tab uses it, leave it.

**(b) `C:\Users\localuser\dev\evertold\frontend\src\routes\(viewer)\+layout.svelte`**

Delete the entire `{#if ownJournal} … {/if}` block at lines 176-199 — the
`data-testid="viewer-back-to-own"` link, its arrow `<svg>`, and its comment — and put in its
place, as the first child of the inner `<div class="flex flex-wrap items-center justify-end
gap-3" data-testid="viewer-bell-slot">` (line 173-ish), before `<NotificationBell />`:

```svelte
			<ShellSwitch current="feed" />
```

Add the same import. No `omit` here — the Viewer's bottom tabs reach only viewer screens, so
both `/home` and `/admin` are the switcher's to offer. Then delete the now-unused `ownJournal`
derived state at line 61 if nothing else reads it (grep first).

The arrow icon is dropped with the link, and that is intended: `ShellSwitch` is worded-only,
which is what makes one component serve three shells. UX-PRINCIPLES §22 requires words, never
icons alone; it does not require an icon.

**(c) `C:\Users\localuser\dev\evertold\frontend\src\routes\admin\+layout.svelte`**

This is the dead end being closed. The header is a single `<nav class="mx-auto flex max-w-3xl
flex-wrap items-center gap-4 p-4">` (line 37) holding the app name, five admin links, and a
sign-out button carrying `ml-auto`. Insert the switcher **between the last admin link
(`nav-backups`, ending line 62) and the sign-out button**, so the admin's own navigation stays
grouped and the switcher reads as leaving it:

```svelte
			<ShellSwitch current="admin" />
```

Add `import ShellSwitch from '$lib/components/ShellSwitch.svelte';` to the script block. The
sign-out button's `ml-auto` keeps it hard right of whatever the switcher renders; the `nav` is
already `flex-wrap`, so added links wrap rather than overflow. Do not restructure the nav, do
not touch `guardShell((facts) => facts.is_steward)` at line 20, and do not add a wrapper `<div>`
around the switcher — it would break the row's `gap-4` spacing.

Note the admin links are plain `underline` text while `ShellSwitch` renders bordered buttons.
That difference is wanted: the five admin links move *within* this shell, the switcher *leaves*
it, and a control that changes app should not look like a tab.

### Step 5 — Publish the session facts on the `/login` → `/admin` path

**Model:** sonnet — a contained extraction plus one call site.

`shell/guard.ts:34-37` documents the gap: `/login` hands off to `/admin` via `adoptIdentity`
alone, never through `/` and never through `identity()`, so `authState.current` is `null` on a
Steward's first admin screen and `ShellSwitch` renders nothing. Close it at the source, with no
new request — `login/+page.svelte` already has both answers in hand.

File: `C:\Users\localuser\dev\evertold\frontend\src\lib\boot\identity.ts`

Extract the `CachedAuth` object literal from inside `identity()` (lines 25-35) into an exported
pure function, and have `identity()` call it so there is one construction of this object:

```ts
/**
 * The session facts, from the two answers that carry them. Pure and exported because `/login`
 * fetches exactly this pair for its own landing decision and used to discard it — leaving
 * `authState` empty on the one path that reaches a shell without passing through here
 * (`shell/guard.ts` documents that gap).
 */
export function cachedAuthFrom(
	status: AuthStatus,
	person: Person,
	journals: Journal[]
): CachedAuth {
	const own = journals.find((journal) => journal.journaler_person_id === person.id);
	return {
		status,
		person_id: person.id,
		journal_id: own?.id ?? null,
		is_steward: person.is_steward,
		display_name: person.display_name,
		has_grants: journals.some((journal) => journal.journaler_person_id !== person.id),
		default_surface: person.default_surface ?? null
	};
}
```

Import `type Person` from `$lib/api/auth` and `type Journal` from `$lib/api/journals` (the file
already imports `fetchMe` and `listJournals` from those modules). Inside `identity()`, replace
the literal with `const auth = cachedAuthFrom(status, person, journals);` and leave the
surrounding order untouched — `adoptIdentity` before `putJournals` is load-bearing and its
comment says why.

File: `C:\Users\localuser\dev\evertold\frontend\src\routes\login\+page.svelte`

Inside the **inner** `try` at lines 42-46, after `const journals = await listJournals();` and
before `landing = decideLandingRoute(person, journals);`, publish the facts:

```ts
				// Publish what we just fetched. This path never runs `identity()` — it is the gap
				// `shell/guard.ts` names — so without this the admin shell's own header has no facts
				// to derive its cross-links from, and a Steward who also writes or reads would land
				// on a screen with no way onward. Same two answers, no extra request.
				const auth = cachedAuthFrom({ setup_complete: true, signed_in: true }, person, journals);
				await rememberAuth(db, auth);
				authState.set(auth);
```

Add the imports: `cachedAuthFrom` from `$lib/boot/identity`, `authState` from
`$lib/boot/authState.svelte`, `rememberAuth` from `$lib/sync/session` (`db` is already imported
for `adoptIdentity`).

Three things must not change:
- the inner `try`/`catch` stays — a `listJournals` failure here must still fall through to the
  `'/admin'` fallback rather than painting a login-failure banner over an authenticated Steward,
  and now a `rememberAuth` failure lands in the same safe place;
- `adoptIdentity(db, person.id)` still runs first, before any of this;
- `{ setup_complete: true, signed_in: true }` is honest here — `login` has just succeeded, and
  an instance without setup complete has no password to accept.

### Step 6 — Update the tests that name the retired test ids

**Model:** haiku — fully mechanical, every occurrence enumerated below, and `just check-fast`
catches any miss immediately.

`data-testid="journaler-back-to-admin"` becomes `shell-switch-admin`; `viewer-back-to-own`
becomes `shell-switch-journal`. Rename the assertions only — do not change what any test is
asserting.

| File | Lines |
|---|---|
| `frontend/src/lib/journaler/journalerShell.svelte.test.ts` | 145, 156 (`journaler-back-to-admin`) |
| `frontend/src/lib/viewer/viewerShell.svelte.test.ts` | 249, 268, 351, 371, 378, 416 (`viewer-back-to-own`) |
| `frontend/e2e/multi-role.spec.ts` | 226 (`journaler-back-to-admin`) |
| `frontend/e2e/viewer-promotion.spec.ts` | 74, 83 (`viewer-back-to-own`) |

Also grep the whole of `frontend/` for both strings before finishing — the table above is from a
scan taken while planning, and a line number may have shifted. `frontend/src/lib/components/
NotificationBell.svelte:164` mentions `viewer-back-to-own` in a **comment** only; update the
comment's wording to name `ShellSwitch` instead, and change no code there.

Leave every `tab-family` assertion alone: that bottom tab is unchanged, which is what
`omit={['feed']}` guarantees.

### Step 7 — New tests

**Model:** sonnet — see the Tests table; copy the harness from the file named there.

Files:
- new `C:\Users\localuser\dev\evertold\frontend\src\lib\shell\surfaces.test.ts` — pure, no fixtures.
- new `C:\Users\localuser\dev\evertold\frontend\src\lib\admin\adminShell.svelte.test.ts` — the admin
  shell has no test file today. Copy the mock preamble and `createRawSnippet` children from
  `frontend/src/lib/viewer/viewerShell.svelte.test.ts:24-58`, mounting
  `routes/admin/+layout.svelte` and seeding through `rememberAuth` as `seedViewer` does at lines
  68-77.
- extend `frontend/src/lib/journaler/journalerShell.svelte.test.ts` and
  `frontend/src/lib/viewer/viewerShell.svelte.test.ts` with the new-offer cases below.

Per CLAUDE.md's test-layering rule, the exhaustive combinations go on `otherSurfaces` with no
`client`/`db` fixture; each shell test keeps one representative case per branch.

### Step 8 — QA handoff

**Model:** sonnet — the handoff; the agent does the work.

Hand off to the `qa-boundary-tester` agent.

- **Files touched:** `frontend/src/lib/shell/surfaces.ts`,
  `frontend/src/lib/components/ShellSwitch.svelte`, `frontend/src/lib/strings.ts`,
  `frontend/src/routes/admin/+layout.svelte`, `frontend/src/routes/(journaler)/+layout.svelte`,
  `frontend/src/routes/(viewer)/+layout.svelte`, `frontend/src/lib/boot/identity.ts`,
  `frontend/src/routes/login/+page.svelte`.
- **Highest-risk areas:** `otherSurfaces` when `authState.current` is `null` (must render
  nothing, never throw); the `omit` interaction with the Journaler's Family tab; that
  `cachedAuthFrom` produces a byte-identical `CachedAuth` to the literal it replaced, since
  `identity()` writes it to IndexedDB and `$state.raw` in `authState` exists because a proxied
  object there could not be structured-cloned.
- **QA mode:** `wiring`

## Tests

Shared fixtures: the mock preamble and `seedViewer`-style `rememberAuth` seeding in
`frontend/src/lib/viewer/viewerShell.svelte.test.ts:24-77`. `surfaces.test.ts` needs none.

| Test name | Setup | Expected |
|---|---|---|
| `a person on one surface is offered nothing` (surfaces.test.ts) | `otherSurfaces('admin', { is_steward: true, has_own_journal: false, has_grants: false })` | `[]` |
| `every surface a person holds is offered except the one they are on` | `otherSurfaces('admin', { is_steward: true, has_own_journal: true, has_grants: true })` | `[{surface:'journal',route:'/home'},{surface:'feed',route:'/feed'}]`, in that order |
| `an omitted surface is not offered even when held` | same facts, `otherSurfaces('journal', facts, ['feed'])` | `[{surface:'admin',route:'/admin'}]` — the Journaler's Family tab case |
| `a surface the person cannot reach is never offered` | `otherSurfaces('feed', { is_steward: false, has_own_journal: false, has_grants: true })` | `[]` — a pure Viewer sees no switcher at all |
| `the order is fixed regardless of which surface you are on` | `otherSurfaces('feed', allThree)` and `otherSurfaces('admin', allThree)` | journal before feed before admin in both |
| `unknown facts offer nothing` | `factsFrom(null)` | `null`, and the component renders no links |
| `the admin shell offers the journal and the feed` (adminShell.svelte.test.ts) | seed `CachedAuth` with `is_steward: true`, `journal_id: 'j1'`, `has_grants: true`; mount the admin layout | `shell-switch-journal` has `href="/home"` and `shell-switch-feed` has `href="/feed"` |
| `a Steward who only administers sees no switcher` (adminShell) | seed `is_steward: true`, `journal_id: null`, `has_grants: false` | neither `shell-switch-journal` nor `shell-switch-feed` is in the document |
| `the admin shell never offers itself` (adminShell) | seed all three roles | `shell-switch-admin` is absent |
| `the admin shell renders its own nav with no session facts` (adminShell) | `authState` null and nothing in Dexie | `nav-backups` renders; no `shell-switch-*` link; no throw |
| `the viewer shell offers the admin screen to a Steward` (viewerShell) | seed `is_steward: true`, `journal_id: null`, `has_grants: true` | `shell-switch-admin` has `href="/admin"` — the leg that did not exist before |
| `the viewer shell still offers the reader their own journal` (viewerShell) | the existing `journal_id: 'j1'` case at line 268 | `shell-switch-journal` has `href="/home"` |
| `the journaler shell offers admin but not the feed` (journalerShell) | seed `is_steward: true`, `journal_id: 'j1'`, `has_grants: true` | `shell-switch-admin` present; `shell-switch-feed` absent; `tab-family` still present |

## Verification

```
just check-fast
just check-e2e-smoke e2e/multi-role.spec.ts e2e/viewer-promotion.spec.ts e2e/shell-guard.spec.ts
just test-matrix-fast
```

`just test-matrix-fast` is required by CLAUDE.md here: this phase touches shared layout (all
three shell headers) and adds a module under `src/lib/shell/`. The two 200%-font-scale profiles
are the ones with a recorded catch for header overflow (`docs/UX-AUDIT.md` findings 2 and 4),
which is the specific risk of adding controls to a header.

No `just test-api-ops` — nothing under `scripts/`, `ops/`, `docker-compose*.yml` or deploy config
is touched.

Manual smoke, the reported scenario end to end: as the Steward, give yourself a journal from
`/admin/people/<you>` and add yourself as a Viewer on a relative's journal. Open the invite link
— you should land on `/feed` (phase 1). From `/feed` the header should offer *My Journal* and
*Look after the family*; from `/admin`, *My Journal* and *Family*; from `/home`, *Look after the
family* — with *Family* still on the bottom bar and not duplicated in the header. Confirm every
hop is one tap and no URL is ever typed.
