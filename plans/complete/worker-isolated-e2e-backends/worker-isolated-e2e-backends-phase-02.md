# Plan: Measure the isolated suite, triage what survives, close out T3

## Phase Context

Phase 2 of 2. Phase 1 (`worker-isolated-e2e-backends-phase-01.md`) gave every Playwright worker
its own uvicorn, port and `EVERTOLD_DATA_DIR`, lifted `workers` to `E2E_WORKERS ?? (CI ? 1 : 6)`,
and moved all 30 remaining specs onto the shared `test` from `e2e/fixtures.ts`. This phase
produces the evidence the brief asks for — three timed `just test-e2e` runs, plus `test-matrix`
and the onboarding drill — decides whether any surviving failure is a product race or a harness
fault, and writes the result into `docs/TEST-PERFORMANCE.md` §T3 (and `docs/BACKLOG.md` if a real
defect is now visible).

Run after `worker-isolated-e2e-backends-phase-01.md` is complete and green. Sized for one
`/implement-plan` session; if interrupted, re-run `/implement-plan` — it resumes from its
checkpoint. Index:
`plans/worker-isolated-e2e-backends/strategy-worker-isolated-e2e-backends.md`.

## Context

The 2-worker cap was justified by a stability claim that the 2026-09-05 baseline disproved:
`test-e2e` took 15m18s and still failed `reactions.spec.ts:141` inside a shared helper
(`e2e/viewer.ts:120`). A single green run at the new worker count proves nothing on a suite with
a documented ~1-in-16 flake (`docs/BACKLOG.md` #18), so the deliverable here is three
consecutive runs with pass/fail and wall-clock for each. The hard rule for the whole phase: **no
assertion may be weakened and no timeout raised to make a run pass.** A spec that still fails
with isolated backends is a finding.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Verification tiers, verbatim | `justfile` — `test-e2e`, `test-matrix`, `drill-onboarding`, `check-fast` |
| Instance table / worker count knob | `frontend/e2e/instances.ts` (`WORKERS`, `E2E_WORKERS`) |
| The section this phase closes | `docs/TEST-PERFORMANCE.md` §T3 (currently lines ~301-368, incl. the verbatim plan-feature prompt) |
| Baseline numbers to compare against | `docs/TEST-PERFORMANCE.md` §T2 table and `justfile:328` measurement comment |
| Where a surviving product race is written up | `docs/BACKLOG.md` — "Next issue number" block at the top (currently 19), item 18 for the closest precedent |
| The failure the baseline hit | `frontend/e2e/reactions.spec.ts:141`, `frontend/e2e/viewer.ts:117-125` (`claimViewerOn` → `join-greeting`) |

## Approach

Measure first, change nothing. Three `just test-e2e` runs back to back, each timed as its own
Bash call (a run at 6 workers should land near 4-5m, comfortably inside the 600s ceiling — if a
run exceeds it, that is itself the finding and gets reported rather than retried differently).
Then one `just test-matrix` and one `just drill-onboarding`. Only after all five results exist
does anything get edited: failures are triaged against the isolation boundary (does the spec
touch state only its own worker's backend holds?), a genuine product race is filed in
`docs/BACKLOG.md` with the same mechanism-naming style item 18 uses, and §T3 is rewritten from
"here is the plan" to "here is what it did", with the real numbers replacing the projected
"~4-5m".

## Implementation Steps

**Model profile:** 1 opus · 3 sonnet

### Step 1 — Three timed `just test-e2e` runs
**Model:** sonnet — running commands and recording exactly what came back.

From the repo root, as **three separate Bash calls**, each with `timeout: 600000`:

```
just test-e2e
```

For each run record, verbatim from the reporter's summary line: the wall-clock Playwright
reports, the passed/failed/skipped counts, and — for any failure — the spec file, line, test
title, and the locator or assertion that timed out. Do not re-run a failed run to "see if it
passes"; a flake that reproduces once in three is exactly the signal this phase exists to
capture.

If a run is killed at the 600s ceiling, stop and report that: it means the new worker count did
not deliver the expected speed-up, which is a result, not a reason to change the plan mid-flight.

Also note, for each run, the delay between the command starting and the first test executing —
that is the sequential `webServer` boot cost for `WORKERS` instances, and §T3 needs it.

### Step 2 — `test-matrix` and the onboarding drill
**Model:** sonnet — two commands, same recording discipline.

```
just test-matrix
just drill-onboarding
```

Separate Bash calls, `timeout: 600000` each. `test-matrix` is the five device-matrix projects
over the audit specs (195 tests, 8m12s at 2 workers on 2026-09-05) — it shares the same config,
so it inherits the isolation and should move too. `drill-onboarding` is the proof that
`playwright.drill.config.ts` still boots its own un-bootstrapped instance on 8174 after phase 1
rewired it through `e2e/instances.ts`; its `rm -rf test-results/drill-data` must still name a
directory that exists.

If `drill-onboarding` fails on its *first* test ("a fresh instance shows the setup screen and
accepts a bootstrap"), the likely cause is a data directory that was not wiped or an instance
that global setup reached — check that `makeInstance(0, 8174, 'drill-data')` really produced
`test-results/drill-data` and that `INSTANCES` contains no entry with that directory
(`e2e/harness.test.ts` asserts the latter).

### Step 3 — Triage every surviving failure
**Model:** opus — deciding whether a failure is a product race, a harness fault, or a spec that
was only ever passing because of the old serialization is exactly the judgment this work exists
to make possible, and getting it wrong buries a real defect.

Everything you need, without opening the other plan:

- **What changed.** Each Playwright worker now runs its own uvicorn on `8180 + parallelIndex`
  with its own `EVERTOLD_DATA_DIR` (`frontend/test-results/e2e-data-<n>`), declared in
  `frontend/e2e/instances.ts`. `frontend/e2e/fixtures.ts` exposes a worker-scoped
  `instanceOrigin` fixture and overrides the `baseURL` option from it; that override reaches the
  `page` fixture, every direct `browser.newContext()` (including in `test.beforeAll`), and the
  `request` fixture. `frontend/e2e/global-setup.ts` bootstraps a Steward on every instance and
  throws if `config.workers !== INSTANCES.length`. Every `e2e/*.spec.ts` imports `test` from
  `./fixtures`; `frontend/e2e/harness.test.ts` pins that.
- **What did not change.** No assertion, no `expect: { timeout: 15_000 }`, no
  `retries: process.env.CI ? 1 : 0`, no product code. Two projects (`desktop-chromium`,
  `mobile-iphone`) still share each worker's instance over the run, which is why
  `frontend/e2e/steward.ts::uniqueName` is still required.

Classify each failure into exactly one of:

1. **Product race** — the spec fails on state within one worker's own backend, with no other
   worker able to touch it. `docs/BACKLOG.md` item 18 is the archetype: `applyPull` in
   `frontend/src/lib/sync/mirror.ts` writing the same mirror row that
   `frontend/src/lib/sync/entries.ts`'s `patchEntry`/`simpleOp`/`setVisibility` hold a
   `serialized()` lock over, so a pull reflecting pre-push server state can overwrite a newer
   local write. Its named symptom is `journaler-publish.spec.ts` › "the custom-audience picker is
   usable before the first save". **Isolation makes these more visible, not less** — do not treat
   one as noise.
2. **Harness fault from this change** — a spec reaching the wrong instance (a claim link on
   another worker's origin, a `request` call hitting worker 0, a context created somewhere the
   `baseURL` override does not reach), or a spec that was relying on state another *spec* left
   behind on the shared database and now has no such state. Fix the harness, never the assertion.
   The tell for the first kind is a URL in the failure output whose port is not this worker's.
   The tell for the second is a spec that passes alone and fails only alongside a specific other
   spec.
3. **Genuinely new information** — a spec that only ever passed because the old 2-worker cap
   serialized it. Treat as a product finding and file it.

For (1) and (3), add an entry to `C:\Users\localuser\dev\evertold\docs\BACKLOG.md`: take the number
from the "**Next issue number:**" line near the top, increment that line immediately, and put the
entry under the severity heading its cost to the family warrants (the file is ordered by
severity, not by number). Follow item 18's shape exactly: name the mechanism and the file, so the
fix does not start with a re-diagnosis; state the observed symptom and the reproduction (which
run of the three, which project, which locator); and say what is *not* yet known. If the failure
is the same mechanism as item 18, extend item 18 with the new evidence rather than opening a
duplicate.

For (2), fix it in the harness and re-run the affected spec through
`just check-e2e-smoke <spec>`; if the fix is more than a few lines, stop and report — a
harness redesign is not this phase's scope.

If all five runs are green: say so plainly and note that `docs/BACKLOG.md` #18's ~1-in-16 flake
did not reproduce in three runs, which is consistent with but not proof of the old contention
having been its trigger. Do not close item 18.

### Step 4 — Close out §T3 and refresh the measurement comments
**Model:** sonnet — writing down measured numbers in an existing document's voice.

1. `C:\Users\localuser\dev\evertold\docs\TEST-PERFORMANCE.md` — rewrite §T3 in the past tense: what
   was done (per-worker instances via `frontend/e2e/instances.ts`; bootstrap stayed in
   `globalSetup` and fans out over every instance; `onboarding-drill.spec.ts` kept its own config
   because Playwright cannot pin a spec to a `parallelIndex`), the three run results with their
   wall-clocks, the `test-matrix` and drill results, the sequential `webServer` boot cost, and
   what remains open (anything filed in `docs/BACKLOG.md` in step 3; CI still at 1 worker and
   why). Keep the verbatim `plan-feature prompt` block — it is the record of what was asked —
   but mark the section as done above it.
2. `docs/TEST-PERFORMANCE.md` §T2's measurement table and its "Measured 2026-09-05" line: update
   the `test-e2e` and `test-matrix` rows with the new figures and today's date. The 15m18s /
   8m12s numbers must not be silently overwritten — show both, so the improvement is legible.
3. `C:\Users\localuser\dev\evertold\justfile:328` — the same measurement comment above the
   verification tiers lists `test-e2e 15m18s, test-matrix 8m12s`. Update both figures and the
   date. Do **not** move `test-e2e` or `test-matrix` out of
   `backend/tests/test_ci_workflow.py`'s `_OVER_CEILING` set on the strength of one measurement,
   even if a run came in under 600s — the ceiling is a hard kill, and a suite that fits it only
   on a quiet 16-core box does not fit it.
4. If step 3 filed anything, add a one-line pointer from §T3 to the new `docs/BACKLOG.md` item,
   the way §T3 already cross-references item 18.

## Tests

This phase adds no automated tests — it is the measurement the previous phase's changes exist to
make possible. `frontend/e2e/harness.test.ts` (added in phase 1) already pins the instance-table
and shared-`test` invariants and runs under `just check-fast`.

| Check | Setup | Expected |
|---|---|---|
| `just test-e2e` run 1 | clean tree, phase 1 green | green; wall-clock recorded |
| `just test-e2e` run 2 | immediately after run 1 | green; wall-clock recorded |
| `just test-e2e` run 3 | immediately after run 2 | green; wall-clock recorded |
| `just test-matrix` | after the three runs | green; wall-clock recorded |
| `just drill-onboarding` | after `test-matrix` | green; the drill's first test still finds an un-bootstrapped `/setup` |
| Diff review | `git diff` over both phases | no changed assertion, `expect.timeout`, `retries`, or product-code line |

## Verification

From the repo root. Each as its own Bash call with `timeout: 600000`; `just check-fast` last, to
confirm the doc edits did not break lint.

```
just test-e2e
just test-e2e
just test-e2e
just test-matrix
just drill-onboarding
just check-fast
```

Report, in the final message: pass/fail and wall-clock for each of the three `test-e2e` runs
individually (not an average), the `test-matrix` and `drill-onboarding` results, the worker count
they ran at, and either "no failures" or the classification and destination of every failure.
`just check-full` remains the human's pre-push gate and is not run from here.
