# Strategy: SvelteKit 3 migration (BACKLOG #44)

## Overview

Move `frontend/` from `@sveltejs/kit` 2.70 / `@sveltejs/adapter-static` 3 to kit `^3.3.1` /
adapter-static `^4.0.1`, closing Dependabot alerts 25, 46, 47, 54, 56 (BACKLOG #44). None of the
alerts is reachable in this static SPA today, but kit 2 stops receiving fixes and every alert
becomes live the moment a server feature is adopted. The migration is split so each phase ends
green: **phase 1 runs entirely on kit 2** and does the bulk, mechanical, forward-compatible work
(`$lib` → `#lib`, route-id `resolve()` calls, a faithful shared `$app/paths` test fake), because
both `#lib` (package.json subpath imports) and `resolve('/(group)/route?query')` already work on
kit 2.70. **Phase 2** is then the small, risky part: the version bump, the tsconfig parent move,
and the service-worker rewrite onto `$app/manifest` / `$app/env` — the offline cache that
protects unsynced drafts, verified by the offline e2e specs.

## Stack Decisions

| Concern | Choice | Why |
|---|---|---|
| `$lib` removal | Mechanical move to `#lib` (package.json `imports`), not `alias: { $lib }` | The alias is deprecated in kit 3 (`module_removed_lib` message); keeping it only defers the same ~1030-import diff. `#lib` works on kit 2 too, so it lands in phase 1 with kit 2 as the safety net. |
| Typed `resolve()` | Route-id form with groups: `resolve('/(journaler)/find')` | Kit 3's `ResolveArgs<T>` treats any `/…` argument as a `RouteId` (pathnames are now base-relative, no leading slash). Route ids already type-check on kit 2.70 and the code already uses them for dynamic routes (`'/(viewer)/read/[id]'`). |
| Query strings | Inside `resolve()`: `` resolve(`/(journaler)/write?prompt=${id}`) `` | `RouteIdWithSearchOrHash` (kit ≥2.70 and 3) — removes the two `eslint-disable svelte/no-navigation-without-resolve` workarounds instead of leaving them unused. |
| `LandingRoute` (`'/home'` …) | Keep pathnames; add `LANDING_ROUTE_ID` map in `src/lib/session.ts` | `LandingRoute` values are pathnames asserted by ~30 cases in `session.test.ts` and `surfaces.test.ts`; only the 4 `resolve()` sites need route ids. |
| `$app/paths` in unit tests | One shared fake `src/lib/testing/appPaths.ts` that strips groups, fills params, keeps `?`/`#` | 36 spec files hand-roll 8 different `resolve` stubs; identity stubs would start emitting `/(journaler)/find` once call sites use route ids. |
| SW precache paths | `` `/${path}` `` over `immutable`/`assets` | Kit 3 manifest entries are `{ path }` objects relative to `paths.base` (no leading slash); this app sets no `paths.base` (`frontend/vite.config.ts`). `$app/paths` has no `base` export in kit 3. |
| SW file layout | Keep single `src/service-worker.ts` | Kit 3 also accepts a `src/service-worker/` directory with its own tsconfig; moving it is churn with no defect behind it. |

## Architecture Overview

```
frontend/
  package.json                 + "imports": { "#lib", "#lib/*" }   (P1)  kit ^3.3.1, adapter-static ^4.0.1 (P2)
  tsconfig.json                extends "$app/tsconfig", owns include/exclude (P2)
  src/
    service-worker.ts          $app/manifest + $app/env (P2)
    service-worker.test.ts     mocks $app/manifest + $app/env (P2)
    lib/
      session.ts               + LANDING_ROUTE_ID (P1)
      testing/
        appPaths.ts            NEW shared $app/paths fake (P1)
        appPaths.test.ts       NEW (P1)
    routes/**, lib/components/**   $lib → #lib (P1), route-id resolve() (P1)
docs/ARCHITECTURE.md           $service-worker wording (P2), $lib → #lib (P1)
docs/BACKLOG.md                #44 closed (P2)
.github/workflows/ci.yml       comment: sync writes node_modules/$app/tsconfig.json (P2)
```

## Infrastructure to Reuse

| Source | What to reuse |
|---|---|
| `frontend/src/lib/admin/personPage/mocks.ts::appPaths` | The `vi.mock('$app/paths', () => import(...).then((m) => m.appPaths()))` factory shape — the shared fake keeps it. |
| `frontend/src/lib/search/searchPage.svelte.test.ts:12-17` | Closest existing faithful stub (strips one group, fills `[id]`); generalised into the shared fake. |
| `frontend/src/lib/viewer/journalSwitch.ts:18` | `JOURNAL_LIST = '/(viewer)/journals/[id]'` — the route-id-with-group precedent. |
| `just check-fast`, `just check-e2e-smoke <specs>` (builds the SPA first) | Per-phase verification. |

## Phase Breakdown

| Phase | Plan file | Name | Deliverable | Depends on |
|---|---|---|---|---|
| 1 | `sveltekit-3-migration-phase-01.md` | Kit-3-ready on kit 2 | `#lib` everywhere, route-id `resolve()` everywhere, shared `$app/paths` fake; still kit 2.70, all tiers green | — |
| 2 | `sveltekit-3-migration-phase-02.md` | Bump to kit 3 | kit ^3.3.1 + adapter-static ^4.0.1, tsconfig on `$app/tsconfig`, SW on `$app/manifest`/`$app/env`, BACKLOG #44 closed | Phase 1 |

## Deferred / Out of Scope for v1

- Moving the service worker into `src/service-worker/` with `$app/tsconfig/service-worker` and
  `self` from `$app/service-worker`.
- Adopting any kit 3 server feature (remote functions, form actions, prerendering) — the reason
  the alerts are unreachable today.
- TypeScript 7 (open Dependabot branch); kit 3.3.1's peer range is `typescript ^6.0.0`.
- Dependabot PR #18 is **already closed** (checked 2026-11-18); nothing to do there.

## End-to-End Verification

After phase 2, from the repo root:

- `just check-fast`
- `just check-e2e-smoke offline.spec.ts search-offline.spec.ts pwa.spec.ts multi-role.spec.ts shell-guard.spec.ts journaler-prompts.spec.ts journaler-write.spec.ts journaler-trash.spec.ts search.spec.ts viewer-landing.spec.ts`
- `just test-matrix-fast` (kit runtime and every shell's links changed)
- Human, before push: `just check-full`. After merge, confirm Dependabot alerts 25/46/47/54/56
  auto-close (`gh api repos/{owner}/{repo}/dependabot/alerts --jq '.[] | select(.state=="open") | .number'`).
