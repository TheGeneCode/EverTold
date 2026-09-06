# Strategy: Worker-isolated e2e backends

## Overview

`frontend/playwright.config.ts` boots **one** uvicorn on port 8173 with one `EVERTOLD_DATA_DIR`
and serves every Playwright worker from it, so `workers` is pinned to 2 (CI: 1) by contention
(`playwright.config.ts:70-89`). That cap was tuned at 193 tests; `test-e2e` is now 290 tests /
15m18s and `test-matrix` 195 / 8m12s (measured 2026-09-05), and the cap still does not buy
stability — the measured run died in a *shared helper* (`e2e/viewer.ts:120`, `join-greeting`)
rather than on anything `reactions.spec.ts:141` asserts. This work gives every worker its own
backend process, its own port and its own SQLite data directory, so the worker count can rise
and so that a failure under parallel load means a product race (`docs/BACKLOG.md` #18) rather
than harness contention. End state: `WORKERS` backends declared in one place
(`frontend/e2e/instances.ts`), a `webServer` **array** built from it, a worker-scoped
`instanceOrigin` fixture that supplies `baseURL`, and a `globalSetup` that bootstraps every
instance.

Phased because the implementation (40 files, incl. a 30-file mechanical import rewrite) and the
verification (three full `just test-e2e` runs, each a separate multi-minute Bash call, plus
`test-matrix` and the drill) are each a session's worth of work, and the verification must run
against an already-green tree — see **Phase split rationale** below.

## Stack Decisions

| Concern | Choice | Why |
|---|---|---|
| One backend per worker | Playwright `webServer: Instance[]` array | Supported since 1.31 (this repo is on **1.61.1**); `webServerPluginsForConfig` iterates `config.webServers`. No supervisor script, no new deployable. |
| Per-worker `baseURL` | Worker-scoped `instanceOrigin` fixture in `e2e/fixtures.ts`, consumed by a `baseURL` fixture override | **Verified empirically in this repo's `node_modules`**: a fixture-overridden `baseURL` reaches (a) the `page` fixture, (b) pages from a manual `browser.newContext()`, and (c) the `request` fixture — Playwright's `_setupArtifacts` auto fixture (`auto: "all-hooks-included"`) copies `_combinedContextOptions` into every context and request context created during the test *and its hooks*. Config `use.baseURL` is static and cannot vary per worker; `TEST_PARALLEL_INDEX` in the env is process-wide and would not help the config. |
| Worker index → instance | `workerInfo.parallelIndex`, **worker**-scoped | Playwright guarantees `0 ≤ parallelIndex < workers`, and reuses the slot when a crashed worker is replaced, so a data directory stays with its index. Worker scope (not `test.info()` inside a test-scoped fixture) is what makes it legal in `test.beforeAll` — `onboarding-drill.spec.ts:45` creates a context there. |
| Bootstrap | **Stays in `globalSetup`**, which now bootstraps *every* instance concurrently | See **Bootstrap: global, per-instance** below. |
| Port block | `8180 + parallelIndex` | Leaves 8173 (old main) and 8174 (drill, unchanged) free, so a stale server from an old checkout cannot silently satisfy `reuseExistingServer: false`. |
| Worker count | `E2E_WORKERS ?? (CI ? 1 : 6)` | 16-core dev box; each worker is one browser + one uvicorn + one SQLite. 6 leaves headroom for the Node runner. CI stays 1: a private repo's `ubuntu-latest` is 2 vCPUs total, and per-worker backends do not create vCPUs. Env-overridable so `check-e2e-smoke` can drop to 2. |
| Data directories | `frontend/test-results/e2e-data-<n>` | Same location and lifecycle as today's `e2e-data` (Playwright clears its `outputDir` before the `webServer` plugins boot), so "delete it to re-run `/setup`" still means the same thing. |

## Bootstrap: global, per-instance — and why

**Decision: bootstrap stays in `globalSetup`; it fans out over all N instances instead of one.**

- Bootstrap is an *instance-lifecycle* fact, not seeding. Keeping it in `globalSetup` preserves
  the invariant every spec is written against — "by the time any spec runs the Steward exists and
  I just sign in" (`e2e/steward.ts::signInAsSteward`) — with zero per-spec conditionals.
- The per-worker-fixture alternative is much larger and riskier: `signInAsSteward`,
  `createJournaler`, `createViewerLink`, `aFamily`, `signInAsNewJournaler` and
  `signInAsNewViewer` all take a bare `Page`, not fixtures. Threading a "has this worker
  bootstrapped yet" fixture through them would touch every helper *and* every call site, for no
  behavioural gain — with one server per worker there is no longer a race to serialize.
- Cost is nil: N `fetch` calls in `Promise.all`, after `webServer` has already opened every port
  (Playwright starts web servers before global setup).
- The `409 is success too` branch is kept per instance, so a warm data directory still works.

**`onboarding-drill.spec.ts` stays on `playwright.drill.config.ts`.** Per-worker instances do
*not* free it, for a mechanical reason: the drill needs an instance nobody has bootstrapped, and
**Playwright has no primitive that pins a spec to a `parallelIndex`** — projects do not map onto
workers. Reserving an un-bootstrapped instance would therefore be unenforceable, and one
mis-scheduled test would make the drill's own first assertion vacuous. What *does* change is the
duplication: the drill config stops carrying its own copy of the command string, the static dir
and the rate-limit env, and builds them from `e2e/instances.ts` like the main config.

## Architecture Overview

```
frontend/
  e2e/
    instances.ts          NEW  the instance table: WORKERS, ports, origins, data dirs,
                               backendCommand(), backendEnv() — imported by both configs
                               and by global-setup.ts. Not collected by either runner
                               (neither *.spec.ts nor *.test.ts).
    harness.test.ts       NEW  Vitest guard: instance-table invariants + "no e2e file may
                               import the runtime `test` binding from '@playwright/test'".
    fixtures.ts           EDIT worker option `instanceOrigins`, worker fixture
                               `instanceOrigin`, `baseURL` override. Sole export of `test`.
    global-setup.ts       EDIT bootstraps every instance; asserts workers === instances.
    *.spec.ts (30 files)  EDIT import { expect, test } from './fixtures'
    steward.ts            EDIT stale "one shared uvicorn + SQLite" rationale in doc comments
    journaler.ts          EDIT   ditto
    viewer.ts             EDIT   ditto
    screens.ts            EDIT   ditto (the `setup` row's comment)
  playwright.config.ts    EDIT workers, use.instanceOrigins, webServer array
  playwright.drill.config.ts EDIT reuses instances.ts; sets use.instanceOrigins
justfile                  EDIT check-e2e-smoke runs at E2E_WORKERS=2
.github/workflows/e2e.yml EDIT artifact exclude e2e-data-* (was e2e-data)
docs/TEST-PERFORMANCE.md  EDIT T3 closed out with measured numbers (phase 2)
docs/BACKLOG.md           EDIT only if a spec still fails with isolated backends (phase 2)
```

## Infrastructure to Reuse

| Source | What to reuse |
|---|---|
| `frontend/playwright.config.ts` (current `webServer.env`) | The whole env block, verbatim, incl. every rationale comment — it moves into `instances.ts::backendEnv` plus the mail/digest/seed block that stays in the main config. |
| `frontend/playwright.config.ts:24-25` | `digestWeekday` computation; stays in the main config (the drill has no mail block). |
| `frontend/e2e/global-setup.ts` | The bootstrap POST, the `409 is success too` rule, and the error copy. |
| `frontend/e2e/fixtures.ts` | `applyFontScale`, `newScaledContext`, `projectFontScale`, and the existing `page` override — the new fixtures sit alongside them. |
| `frontend/e2e/urls.test.ts`, `screens.test.ts` | The shape of a Vitest unit test over e2e helpers (`e2e/*.test.ts`, `server` project in `vite.config.ts`) — `harness.test.ts` copies it. |
| `backend/tests/test_ci_workflow.py` | Precedent for a test that pins harness wiring so it cannot drift; `harness.test.ts` is the frontend equivalent. |

## Phase Breakdown

| Phase | Plan file | Name | Deliverable | Depends on |
|---|---|---|---|---|
| 1 | `worker-isolated-e2e-backends-phase-01.md` | Per-worker backends and the fixture that addresses them | N isolated instances, `workers` off the cap, 30 specs on the shared `test`, a guard test, green `just check-fast` and a narrow e2e smoke | — |
| 2 | `worker-isolated-e2e-backends-phase-02.md` | Measure, triage, and close out T3 | 3× `just test-e2e` + `test-matrix` + `drill-onboarding` with pass/fail and wall-clock, any surviving failure written up in `docs/BACKLOG.md`, `docs/TEST-PERFORMANCE.md` T3 closed with real numbers | Phase 1 green |

### Phase split rationale

This is a **session-sizing** split, not a signal split — only one layer (the test harness) is
touched and there is no schema. Two things force it:

1. `~/.claude/hooks/implement_guard.py` denies backgrounding while a plan checkpoint is in
   flight, and a synchronous Bash call is capped at 600s. Phase 2 is five multi-minute
   commands; bundling them behind Phase 1's 40-file edit risks losing the edit to a killed
   session.
2. Measurement is only meaningful on a tree that is already lint-clean and unit-green. Phase 1
   ends at `just check-fast` + a narrow `check-e2e-smoke`; Phase 2 starts from there.

## Deferred / Out of Scope for v1

- **Folding `onboarding-drill.spec.ts` into the main config.** Ruled out above (no
  `parallelIndex` pinning primitive). Its separate config survives, deduplicated.
- **Raising CI's worker count above 1.** The `ubuntu-latest` runner is 2 vCPUs for browsers *and*
  backends; revisit only with a measurement from `e2e.yml`, not from the dev box.
- **Fixing `docs/BACKLOG.md` #18** (the pull-vs-local sync race). This work exists to make that
  race *visible*, not to fix it.
- **Speeding up per-instance boot.** Playwright sets its `webServer` plugins up sequentially
  (`createPluginSetupTasks` maps one task per plugin and tasks run in order), so N instances cost
  N × (alembic upgrade + uvicorn listen) before the first test. Phase 2 measures it; the
  mitigation shipped in Phase 1 is `E2E_WORKERS=2` for `check-e2e-smoke`.
- **Any change to an assertion, an `expect` timeout, or `retries`.** Explicitly forbidden by the
  brief: if a spec fails with isolated backends, that is a finding, not a knob.

## End-to-End Verification

Run from the repo root unless stated. Commands are the `justfile` tiers verbatim
(`CLAUDE.md` § Workflow).

```
just check-fast                                   # phase 1 — lint + unit, both stacks
cd frontend && npx playwright test --config playwright.drill.config.ts \
    --project=desktop-chromium -g "a fresh instance shows the setup screen"
just check-e2e-smoke e2e/reactions.spec.ts e2e/health.spec.ts

just test-e2e                                     # phase 2 — three times, timed
just test-matrix
just drill-onboarding
```

Done when: `just test-e2e` is green three consecutive times at the new worker count with its
wall-clock recorded for each; `test-matrix` and `drill-onboarding` are green; no assertion,
`expect.timeout` or `retries` value changed anywhere in the diff.
