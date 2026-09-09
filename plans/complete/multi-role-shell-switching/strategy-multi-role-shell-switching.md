# Strategy: Multi-role shell switching

## Overview

`plans/complete/15 - multi-role-people/` made it *possible* for one Person to be a Steward, a
Journaler and a Viewer at once — the guards admit them, `default_surface` lets a family pick
where they land, and the claim endpoint already derives its greeting from what the link is for.
What it did not build is a way to **move between** the surfaces a person holds once they are in
one. The result is two live defects: redeeming a viewer invite link lands a Steward in `/admin`
(the link's purpose is discarded at the final navigation), and `/admin` links to no other shell
at all, so there is no way out of it.

The end state: a claim link lands you on the surface the link was *for* whenever you can reach
it, and every shell you hold shows worded links to every other shell you hold, from one
component with one surface table behind it. Two phases, because the two defects share only that
table and each has its own test surface; each phase fits one `/implement-plan` session.

No backend change, no migration, no new endpoint. Every fact needed is already on the wire and
already cached.

## Stack Decisions

| Concern | Choice | Why |
|---|---|---|
| How the claim link's purpose survives `/join` → `/` → `routeFromRoot` | A one-shot in-memory module store, `$lib/boot/claimIntent.ts` — `rememberClaimIntent(surface)` / `takeClaimIntent()` (clears on read) | The alternative, a `?surface=` query param, is forgeable by pasting a URL and lingers in history. An SPA `goto` never reloads the page, so a module-level variable survives the hop; a hard refresh clears it, which is the correct behaviour for a one-shot intent tied to a single link redemption. |
| Where the intent enters the routing decision | A **second parameter** on `landingRouteFor(facts, intent?)`, not a new `LandingFacts` field | `LandingFacts` is also what `shell/guard.ts::applyDecision` passes on every navigation. A field there would let a stale claim intent steer an ordinary guard redirect. A parameter keeps "what this link was for" separate from "what the family chose", and `guardShell` simply passes nothing. |
| Intent vs `default_surface` precedence | Intent wins, then `default_surface`, then the cascade — all three validated by the same `reachable` predicate | The existing rule holds unchanged: *an override reorders legitimate destinations, it never invents one* (`session.ts:78-95`). A viewer link handed to somebody with no grant still falls through to the cascade rather than stranding them on a shell whose guard bounces them straight back. |
| One switcher, not more one-off links | A pure `$lib/shell/surfaces.ts` (which surfaces does this person hold, minus the one they are on) plus a single `$lib/components/ShellSwitch.svelte` rendered in all three shell headers | The asymmetry this plan fixes was *caused* by adding cross-links one shell at a time. One table, one component: adding a fourth surface later touches one file. |
| Component lives in `lib/components/`, the table in `lib/shell/` | `strings.hardcoded.test.ts:18-21` globs `routes/**/*.svelte` and `lib/components/**/*.svelte` only | A `.svelte` file under `lib/shell/` would silently escape the central-strings guard. The pure table has no copy in it and belongs beside `guard.ts`. |
| Header, not a bottom tab | Both existing cross-links (`journaler-back-to-admin`, `viewer-back-to-own`) already live in the header | `docs/UX-AUDIT.md` finding #2: the bottom bar already carries four tabs and a conditional fifth, and a sixth reflows at 200% font scale. The header is built to wrap (`flex-wrap`, and both shells say so in comments); the tab bar is not. |
| The journaler keeps its Family bottom tab | `ShellSwitch` takes an `omit` prop naming surfaces this shell already reaches from its tab bar | Two controls to `/feed` in one viewport is clutter (UX-PRINCIPLES §19), and deleting an established elder-facing tab is a regression. One line of configuration per shell, no duplicated logic. |
| Test ids | New, uniform `shell-switch-admin` / `shell-switch-journal` / `shell-switch-feed`; the old `viewer-back-to-own` and `journaler-back-to-admin` retire | A generic component emitting per-shell legacy ids would encode the asymmetry it exists to remove. The rename is mechanical and fully enumerated in phase 2, and the three affected e2e specs are named in that phase's Verification. |
| `authState` after `/login` → `/admin` | Phase 2 publishes the facts `login/+page.svelte` **already fetches**, via a shared `cachedAuthFrom()` helper extracted from `identity()` | `shell/guard.ts:34-37` documents this exact gap: `/login` hands off to `/admin` without ever running `identity()`, so nothing has populated `authState` and a facts-derived switcher would render empty on a Steward's first admin screen. No new request — `login` already has `person` and `journals` in hand. |

## Architecture Overview

```
frontend/src/lib/
  boot/
    claimIntent.ts                    # NEW (phase 1) — one-shot claim-link intent
    claimIntent.test.ts               # NEW (phase 1)
    identity.ts                       # MOD (phase 2) — extract cachedAuthFrom()
  shell/
    guard.ts                          # UNCHANGED — its decision is correct
    surfaces.ts                       # NEW (phase 2) — pure: which surfaces are held
    surfaces.test.ts                  # NEW (phase 2)
  components/
    ShellSwitch.svelte                # NEW (phase 2) — the one switcher
    shellSwitch.svelte.test.ts        # NEW (phase 2)
  session.ts                          # MOD (phase 1: intent param; phase 2: export the table)
  session.test.ts                     # MOD (phase 1, phase 2)
  strings.ts                          # MOD (phase 2) — shellSwitch.* labels
  journaler/journalerShell.svelte.test.ts   # MOD (phase 2) — testid rename
  viewer/viewerShell.svelte.test.ts         # MOD (phase 2) — testid rename
  admin/adminShell.svelte.test.ts     # NEW (phase 2) — the admin shell has no test file today

frontend/src/routes/
  +layout.svelte                      # MOD (phase 1) — routeFromRoot consumes the intent
  join/+page.svelte                   # MOD (phase 1) — remembers the intent before goto('/')
  join/joinPage.svelte.test.ts        # MOD (phase 1)
  login/+page.svelte                  # MOD (phase 2) — publish facts to authState
  admin/+layout.svelte                # MOD (phase 2) — + ShellSwitch
  (journaler)/+layout.svelte          # MOD (phase 2) — back-to-admin link → ShellSwitch
  (viewer)/+layout.svelte             # MOD (phase 2) — back-to-own link → ShellSwitch

frontend/e2e/
  multi-role.spec.ts                  # MOD (phase 2) — testid rename + a new admin→feed leg
  viewer-promotion.spec.ts            # MOD (phase 2) — testid rename
```

## Infrastructure to Reuse

| Source | What to reuse |
|---|---|
| `frontend/src/lib/session.ts:67-77` | `SURFACE_ROUTES` — the single table mapping `'admin' \| 'journal' \| 'feed'` to a route and a `reachable(facts)` predicate. Both phases build on it; neither duplicates it. |
| `frontend/src/lib/session.ts:53-65` | `LandingFacts` — the three flags plus `default_surface`, already the shape the offline boot path caches. |
| `frontend/src/lib/boot/authState.svelte.ts:29-35` | `authState.current` — reactive `CachedAuth`, already how both non-admin shells derive their cross-links. `$state.raw`; replace the whole object, never mutate a field. |
| `frontend/src/lib/boot/identity.ts:16-49` | `identity()` — builds `CachedAuth` from `fetchMe()` + `listJournals()`. Phase 2 extracts its object literal as `cachedAuthFrom()`. |
| `frontend/src/lib/api/auth.ts` | `ClaimResult.role: 'steward' \| 'journaler' \| 'viewer'` — already derived server-side from the link's purpose (`backend/src/evertold/api/auth.py:487-496`). Phase 1 stops throwing it away. |
| `frontend/src/routes/(journaler)/+layout.svelte:144-155` | The exact markup, classes and placement of a header cross-link — `flex min-h-touch items-center rounded-xl border border-neutral-400 px-4`. `ShellSwitch` adopts it verbatim. |
| `frontend/src/lib/viewer/viewerShell.svelte.test.ts:24-77` | The shell-test harness: `$app/state` / `$app/paths` / `$app/navigation` mocks, `seedViewer()` writing a `CachedAuth` through `rememberAuth`, `createRawSnippet` children. Both new shell tests copy this shape. |
| `frontend/src/routes/join/joinPage.svelte.test.ts:20-33` | `claimResult()` factory and the `$app/navigation` + `$lib/api/auth` mocks. Phase 1 extends this file rather than starting a new one. |

## Phase Breakdown

| Phase | Plan file | Name | Deliverable | Depends on |
|---|---|---|---|---|
| 1 | `multi-role-shell-switching-phase-01.md` | Landing honours the link | `landingRouteFor(facts, intent?)`; `$lib/boot/claimIntent.ts`; `/join` remembers the intent, `routeFromRoot` spends it. A Steward redeeming a viewer invite lands on `/feed`. | — |
| 2 | `multi-role-shell-switching-phase-02.md` | One switcher, every shell | `$lib/shell/surfaces.ts`; `ShellSwitch.svelte` in all three shell headers; `authState` populated on the `/login` → `/admin` path. `/admin` stops being a dead end. | Phase 1 (exports `SURFACE_ROUTES` and `Surface`) |

## Deferred / Out of Scope for v1

- **Letting the elder choose their own landing surface.** Still a non-goal —
  `plans/complete/15 - multi-role-people/strategy-multi-role-people.md:138-141`, UX-PRINCIPLES
  §15. `default_surface` stays the Steward's setting on `/admin/people/<id>`. This plan adds a
  way to *move*, never a way to change what a family chose.
- **A Steward reading a journal they merely administer.** Unchanged: administering is not
  reading, `visible_entry_filter` keeps no steward branch, and the switcher only ever offers
  `/feed` to somebody who holds a real `Grant`.
- **Persisting the last-used surface** ("put me back where I was"). That is a fourth notion of
  landing on top of intent, `default_surface` and the cascade; it needs its own design.
- **Two journals for one person.** `give_journal` still refuses a second one
  (`AlreadyWritesError`); `docs/FUTURE-IDEAS.md` item 13.

## End-to-End Verification

After both phases:

```
just check-fast
just check-e2e-smoke e2e/multi-role.spec.ts e2e/viewer-promotion.spec.ts e2e/shell-guard.spec.ts e2e/viewer-landing.spec.ts
just test-matrix-fast
```

`test-matrix-fast` is required because phase 2 adds a control to all three shell headers and a
module under `src/lib/shell/` — the two 200%-font-scale profiles are the ones with a recorded
catch for header overflow (`docs/UX-AUDIT.md` findings 2 and 4).

Manual smoke, the exact scenario reported: as the Steward, give yourself a journal from
`/admin/people/<you>`, then add yourself as a Viewer on a relative's journal and open the invite
link. You should land on `/feed`, not `/admin`. From `/feed`, the header should offer *My
Journal* and *Look after the family*; from `/admin`, it should offer *My Journal* and *Family*;
from `/home`, *Look after the family* (Family stays the bottom tab). Every hop reachable in one
tap, no URL typing.
