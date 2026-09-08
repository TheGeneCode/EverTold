# Test performance — the gate is outgrowing the workflow

Things that make the **verification loop** slow or unrunnable, not things that are wrong with
the product. Product defects live in `docs/BACKLOG.md`; new capability lives in
`docs/FUTURE-IDEAS.md`.

Ordered by severity, and severity here means *what it costs a working session* — wall-clock
per phase, and whether the step can complete at all inside `/implement-plan` — not what it
costs to fix. Workflow-breaking items first (a gate that cannot finish is a gate that gets
skipped), then compounding costs that grow with every commit, then fixed overheads, then
policy.

Every entry names the mechanism, the file and the measured number, so the fix does not start
with a re-diagnosis.

## Issue numbering

**Next issue number: T7**

`T`-prefixed IDs are a separate namespace from `BACKLOG.md`'s numbers — the two documents
number independently and will not collide. Issue numbers are permanent IDs. Do not reuse a
number when an issue is closed or removed. When adding an issue, use the number shown above,
then increment it immediately.

---

## Measurement baseline

Originally verified against the tree at `e217440` (2026-09-04), measured 2026-09-05 on the
Windows dev box: 16 cores, Git Bash, `pytest -n auto` therefore 16 xdist workers.

| Step | Measured | Notes |
|---|---|---|
| `lint-api` | ~1s | clean |
| `test-api` (`-n auto`) | **118.59s (1m59s)** | 3446 tests, 1 skipped, green — post-T1 |
| `test-api-fast` (`-n auto`) | **65.93s-72.78s** | 3317 tests, 1 skipped — `test-api` minus `ops` marker, measured 2026-09-08 (includes the 14 tests this plan's own guard modules added) |
| `test-api-ops` (serial) | **105.32s** | 144 tests, `ops`-marked only, run serially, measured 2026-09-08 |
| `test-api` (serial, no `-n`) | **~11m40s (projected)** | not re-measured in-plan (exceeds the 600s Bash cap); projected from 2014 migrating-fixture tests × (193ms − 1.31ms) saved off the 18m08s pre-T1 figure |
| `lint-web` | 1m13s | prettier+eslint 58s, svelte-check 15s |
| `test-web` | 36s | 1935 tests across 123 files |
| `build-web` | ~20s | shared dependency of both Playwright recipes |
| `test-e2e` | ~~15m18s~~ → **5.1–5.3m** | 290 tests, was 2 workers/1 failed, now 6 workers isolated per T3; 3 runs 2026-09-05: 265p/2f, 264p/3f, 264p/3f — real failures, see `docs/BACKLOG.md` #18, #19 |
| `test-matrix` | ~~8m12s~~ → **3.4m** | 195 tests, 5 device profiles, green (was green at the old figure too) |
| `test-matrix-fast` | **1.9m** (124s incl. `build-web`) | 78 tests on the 2 × 200% font-scale profiles, 72 passed / 6 skipped, green — measured 2026-09-08 (T5) |
| `audit` | ~45s | **estimated, not measured** — network-bound |
| **`check-fast` total** | **~3m49s (estimated)** | sum of the rows above it, post-T1; re-verify against a direct `just check-fast` run |
| **`just check` total** | **~25 min** | post-T5, whose device-matrix leg is `test-matrix-fast`; if nothing flakes, ~40 min with one e2e re-run |

Two honesty notes on the baseline: the `test-e2e` figure was taken while a separate 2m21s
pytest group ran on the same box, so it is mildly inflated — call it ~14m. And `audit` is the
one row above that was estimated rather than timed.

The `test-api` and `check-fast` rows were re-measured against the tree at `8934a42`
(2026-09-05) after T1 landed. The `test-e2e` and `test-matrix` rows were re-measured again on
2026-09-05, on the same 16-core dev box, after the per-worker-instance change landed (T3) —
see T3 for the full three-run detail. Every other row is unchanged from the original baseline
at `e217440` (2026-09-04) and has not been re-verified since.

### Growth — what actually changed

Nothing became slower per-test. The suite grew on **two multiplying axes at once**:

| Date | backend test files | migrations | e2e specs |
|---|---|---|---|
| 2026-07-20 | 22 | 3 | 1 |
| 2026-08-13 | 98 | 9 | 23 |
| 2026-09-04 | 138 | 19 | 36 |

Backend test files 6.3x and migrations 6.3x. Those two multiply (T1). E2e specs 36x, now run
across 7 Playwright projects (T3, T5).

Current ratios: ~42k LOC of source against ~94.6k LOC of tests (**2.25:1**; backend alone is
22.8k vs 59.2k, **2.6:1**), 5,849 tests total. That ratio is a *consequence* of the workflow,
not an accident — see the next section, and T6.

---

## How `/implement-plan` interacts with all of this

This section is why the items below are ranked the way they are. Three mechanisms in
`~/.claude/commands/implement-plan.md` and `~/.claude/hooks/implement_guard.py` turn suite
runtime into session runtime super-linearly.

**1. There is a hard 10-minute ceiling on any single verification command.**

`implement_guard.py` registers a `PreToolUse` hook on `Agent|Bash` that **denies
`run_in_background: true`** whenever an `implement-checkpoint-*.md` is in flight, and tells
the caller to "raise `timeout` (up to 600000 ms)" instead. 600000 ms is the Bash tool's hard
maximum. So while a plan is being implemented, every verification command must finish inside
**600 seconds**, synchronously, or it is killed.

Against the baseline above:

| Command | Time | Fits in the 600s ceiling? |
|---|---|---|
| `just test-api` (`-n auto`) | 3m24s | ✅ 34% of budget |
| `just test-matrix` | 8m12s | ⚠️ 82% of budget — one slow day and it dies |
| `just test-e2e` | 15m18s | ❌ **cannot complete** |
| `just check` | ~30m | ❌ **cannot complete** |
| serial `pytest` (no `-n auto`) | 18m08s | ❌ **cannot complete** |

This is the single most important fact in this document. `just check` — the recipe the
justfile calls "Pre-commit gate" — **cannot be executed by the workflow that is supposed to
run it.** An agent that tries either burns 10 minutes and gets a timeout with no result, or
quietly substitutes a narrower command. Neither is the gate the recipe claims to be. T2 is
this item.

> **Mechanisms 2 and 3 resolved 2026-09-05** in `~/.claude/commands/implement-plan.md` and
> `~/.claude/agents/qa-boundary-tester.md`: Step 4 and the QA agent now run only the test
> files they touched, the fast tier runs exactly once per phase (new Step 5b), and the agent's
> "one test per matrix cell" mandate is replaced by an admission test with an 8-test default
> cap and a layering rule (see T6). Measured before the change, across 125 QA runs on this
> repo: median 55 turns and 5.1M cached input tokens per run, 17 whole-suite commands killed
> at the 600s ceiling. The text below is kept as the record of why.

**2. Every phase pays the suite cost at least twice.**

`/implement-plan` Step 4 runs the plan's Verification commands. Step 5 then spawns
`qa-boundary-tester` with `run_in_background: false`, and the user-global CLAUDE.md instructs
that agent to "run the project's build/tests + linter (0 warnings)". So the tests run once
inline and again inside the subagent, minimum — more if Step 4 fails and is fixed, or if the
QA agent's new tests fail on first run. A phase whose verification block costs 5 minutes costs
10–15 minutes of pure test execution before anything is committed.

`/implement-queue` then multiplies that by the number of phases, unattended, committing after
each. A six-phase feature at 12 minutes of testing per phase is over an hour of the session
spent watching tests, with the model idle and blocked (backgrounding denied) for all of it.

**3. The QA step is also the growth engine.**

`qa-boundary-tester`'s stated deliverable is "a **complete test suite** with one or more tests
for every cell" of an exhaustive boundary matrix, written into the project's framework. Every
phase therefore *permanently* adds tests, and — because the matrix is built per function
rather than per layer — many of those land as API-level tests holding a DB fixture when the
boundary being checked is a pure function (T6). This is why the ratio is 2.25:1 and why
2014 of 2946 backend test functions request a migrating fixture.

The loop is self-reinforcing: more tests → slower phases → more of the session spent in Step 4
and Step 5 → and Step 5 adds more tests. Nothing here is *wrong* — the code quality is the
return on that investment — but the cost side has no brake, and T1 makes each new migration
raise the price of every test written before it.

**Consequence for prioritisation.** T1 and T2 are not "nice speedups." T1 removes a cost that
compounds with every future migration, and T2 is the difference between a gate that runs and
a gate that cannot. Both are worth doing before the next multi-phase feature; the rest can
follow.

---

## P0 — The gate cannot run inside the workflow that runs it

### T2. `just check` exceeds `/implement-plan`'s hard 600s command ceiling by 3x

> **Resolved 2026-09-05.** `justfile` now defines `check-fast` (lint + unit tests, both stacks,
> ~5m15s), `check-e2e-smoke <specs>` (Playwright on a named spec list, both functional
> projects) and `check-full` (the former `check`, coverage unchanged; `check` is now an alias
> for it). `CLAUDE.md` § Workflow points `/implement-plan` Step 4 and the qa-boundary-tester
> handoff at `check-fast` + `check-e2e-smoke`. `.github/workflows/ci.yml` is unchanged and
> still enforces the full set. `backend/tests/test_ci_workflow.py` guards the tier definitions
> against drifting back over the ceiling. The analysis below is kept as the record of why.

`justfile:323` defines `check: lint-api test-api lint-web test-web test-e2e test-matrix audit`
and comments it "Pre-commit gate". Measured end-to-end it is ~30 minutes. `implement_guard.py`
denies backgrounding during a plan and caps a synchronous Bash call at 600000 ms, so this
recipe — and `test-e2e` alone, at 15m18s — is unrunnable from `/implement-plan` or
`/implement-queue`. `test-matrix` at 8m12s clears the bar by 1m48s, which is not margin.

The repo has already reached this conclusion once, on the CI side, and did not carry it back
to the local gate. `.github/workflows/e2e.yml:3-4` says, in its own words: *"Deliberately not
on push: the two Playwright suites run for tens of minutes and a gate that slow gets switched
off."* E2e runs nightly on a schedule there, split across two parallel runner jobs. Meanwhile
`just check` still bundles both Playwright recipes into the local pre-commit path, where the
600s ceiling makes them impossible rather than merely slow.

The phase plans themselves already work around this by hand: every `## Verification` block in
`plans/complete/` names *narrow* commands (`uv run pytest tests/test_admin_grants.py -x -q`,
`npx playwright test e2e/admin-grants.spec.ts e2e/viewer-no-leak.spec.ts`) rather than
`just check`. So the workflow is already doing the right thing informally, per-plan, with no
shared definition of what "enough" means — which means it is re-decided, differently, in every
plan.

**Fix:** split the gate into tiers that map onto the ceiling. `check-fast` = `lint-api` +
`test-api` + `lint-web` + `test-web` ≈ **5m15s**, comfortably inside 600s, and the default for
per-change and per-phase verification. `check-full` = everything, for pre-push and for the
human. Then make the split authoritative: point CLAUDE.md § Workflow at `check-fast` as the
implement-plan/QA command so plans stop hand-rolling their own scope, and leave `check-full`
mirroring what CI already enforces. Consider a `check-e2e-smoke` tier naming the handful of
specs that cover the touched surface, since that is what plans are approximating today.

**Tradeoff:** e2e regressions surface at pre-push or from the nightly CI run rather than at
phase-commit time. That is a real coverage-latency loss — but it is the latency the project
already accepted for CI, and the current arrangement does not actually buy the earlier signal,
since the command cannot complete.

> **plan-feature prompt**
>
> Split the `check` recipe in `justfile` into tiers sized for the 600-second ceiling that
> `~/.claude/hooks/implement_guard.py` imposes on any single Bash command during
> `/implement-plan` (backgrounding is denied while a plan checkpoint is in flight, so every
> verification command must finish synchronously inside 10 minutes).
>
> Measured on 2026-09-05: `lint-api` ~1s, `test-api` 3m24s, `lint-web` 1m13s, `test-web` 36s,
> `test-e2e` 15m18s, `test-matrix` 8m12s, `audit` ~45s, full `check` ~30m.
>
> Define at least `check-fast` (lint-api + test-api + lint-web + test-web, target under 6
> minutes) and `check-full` (the current `check`, unchanged in coverage). Consider a
> `check-e2e-smoke` tier that takes a spec list, since every `## Verification` block under
> `plans/complete/` currently hand-picks narrow pytest and Playwright invocations to work
> around this same ceiling — look at several of them and design the tier around what they
> actually do.
>
> Update `CLAUDE.md` § Workflow to name which tier `/implement-plan` Step 4 and the
> `qa-boundary-tester` handoff should run, and update `README.md` where it documents the
> gate. Keep `.github/workflows/ci.yml` enforcing the full set — the tiers are about local
> and in-workflow runs, and CI must not get weaker. Do not change what any test asserts.

---

## P1 — Costs that compound with every commit

### T1. ~~Every DB-backed test replays all 19 Alembic migrations from scratch~~ — FIXED 2026-09-05

`backend/tests/conftest.py`'s `run_migrations()` calls `upgrade_to_head()`, and it is reached
from `_app_client()` (via the `client` and `spa_client` fixtures), from `db_session`, and from
`instance`. Decomposed on this box:

```
upgrade_to_head : 193.0 ms   ← 88% of fixture cost
create_app      :   1.5 ms
TestClient life :  25.1 ms
TOTAL fixture   : 219.6 ms
```

**2014 of 2946 backend test functions (68%) request one of those fixtures.** 2014 × 193ms =
**6.5 minutes of pure schema replay**, 36% of the 18m08s serial run. It is also a plausible
part of why xdist only returns 5.3x on 16 cores: 2014 tests each writing a fresh SQLite file
through 19 DDL steps is disk contention, not CPU work.

The compounding is the real problem. Cost ≈ tests × migrations, and both grew 6.3x since July.
**Every new migration now adds ~10ms × 2014 tests ≈ 20 seconds to the serial suite,
permanently**, and the project is adding roughly two migrations a week.

Verified alternative: migrate once into a template `.db` (319,488 bytes at head) and copy it
per test. Measured **1.31 ms vs 193 ms — 147x**, and flat as migrations accumulate.

**Resolved 2026-09-05.** `backend/tests/conftest.py` now migrates once per pytest run into a
content-keyed template SQLite file — `_schema_template`, an autouse session fixture guarded by
a `FileLock` so exactly one xdist worker builds it — and copies it into each test's
`EVERTOLD_DATA_DIR` via `provision_schema()`. `_app_client()`, `db_session` and `instance` call
it instead of migrating; `run_migrations()` keeps its exact name, signature and behaviour, so
`test_migrations.py`, `test_ops_migrate.py` and the other modules that assert on migration
*behaviour* rather than merely needing a schema are untouched and still exercise the real
Alembic replay. The template is keyed on the head revision plus a digest of every file in
`alembic/versions/`, so an edited-in-place migration invalidates it exactly like a new one.
New coverage in `backend/tests/test_schema_template.py` asserts the copy is schema-identical to
a fresh `alembic upgrade head` (FTS5 triggers included) and that the fingerprint changes when a
migration script is edited.

| Command | Before | After |
|---|---|---|
| `uv run pytest -q` (8-module slice, 315 tests) | 135.97s | 67.23s |
| `just test-api` (`-x -q -n auto`) | 171.28s | 118.59s |

Measured 2026-09-05 on the tree at `8934a42`. The model↔migration drift guarantee now rests on
`test_migrations.py::test_migration_matches_metadata` alone, by design — every other test's
schema comes from a copy of the database that test already validates.

**Tradeoff, stated honestly:** the conftest docstring currently justifies per-test migration as
"catches model↔migration drift". That guarantee moves from 2014 tests to one —
`test_migration_matches_metadata` in `test_migrations.py`, which is where it already lives and
is already asserted. Drift is a property of the schema, not of each test, so paying for it 2014
times buys nothing the single test does not already catch. The genuine loss is narrower: a
migration that succeeds on an empty DB but corrupts state would still be caught, but a *stale
template* (built before a newly added migration) would silently serve the old schema — so the
template must be keyed on the head revision, not cached across runs.

> **plan-feature prompt**
>
> Replace per-test Alembic replay in `backend/tests/conftest.py` with a session-scoped template
> database that is copied per test.
>
> Measured 2026-09-05: `upgrade_to_head()` costs 193ms and is 88% of the ~220ms fixture setup;
> 2014 of 2946 backend test functions request a migrating fixture (`client`, `db_session`,
> `spa_client`, `instance`, `app_db`, `blob_root`), totalling ~6.5 minutes of the 18m08s serial
> run. Copying a pre-migrated 320KB SQLite file instead measures 1.31ms — 147x cheaper — and
> does not grow as migrations are added (there are 19 now, growing ~2/week, each currently
> adding ~20s to the serial suite forever).
>
> Migrate once into a template file and `shutil.copy2` it into each test's `EVERTOLD_DATA_DIR`.
> It must be xdist-safe: `just test-api` runs `-n auto` (16 workers here), so use
> `tmp_path_factory`'s shared-root pattern or an equivalent lock so exactly one worker builds
> the template and the rest wait and reuse it. Key the template on the current head revision so
> a newly added migration can never be served a stale schema.
>
> `backend/tests/test_migrations.py` must keep exercising the real
> `upgrade_to_head`/`command.upgrade`/`command.downgrade` path unchanged — it is the module that
> tests migrations, including downgrade round-trips and the unsubscribe-token backfill. Audit
> the other fixture users for any test that asserts on migration behaviour rather than merely
> needing a schema, and leave those on the real path too.
>
> Update the conftest docstrings: the "every test builds its schema the way production does"
> rationale becomes "one test does" (`test_migration_matches_metadata`), and the reasoning for
> that change should be written down, not silently dropped. Report before/after timings for both
> `uv run pytest -q` and `just test-api`. No test's assertions may change.

### T3. ~~The e2e suite is capped at 2 workers by shared-backend contention, and flakes anyway~~ — RESOLVED 2026-09-05

> **Resolved 2026-09-05.** `frontend/e2e/instances.ts` now gives every Playwright worker its own
> uvicorn (`8180 + parallelIndex`) and its own `EVERTOLD_DATA_DIR`; `workers` is
> `E2E_WORKERS ?? (CI ? 1 : 6)`. Bootstrap stayed centralized in `global-setup.ts`, which now
> fans a Steward out over every instance in the table instead of booting one; it still refuses
> the run if `config.workers !== INSTANCES.length`, so the instance table, `workers`, and the
> `webServer` array can never drift apart silently. `onboarding-drill.spec.ts` kept its own
> `playwright.drill.config.ts` and un-bootstrapped instance on 8174 — Playwright cannot pin a
> spec to a specific `parallelIndex`, so the drill's "nobody has bootstrapped this yet" premise
> cannot share the fanned-out `globalSetup`, isolation or no.
>
> Three consecutive `just test-e2e` runs at 6 workers (2026-09-05, same 16-core dev box as the
> original 15m18s baseline): **run 1 — 265 passed, 2 failed, 23 skipped, 5.1m; run 2 — 264
> passed, 3 failed, 23 skipped, 5.3m; run 3 — 264 passed, 3 failed, 23 skipped, 5.3m.** All three
> failures are real, not the contention class this fix targeted: `search.spec.ts:52` and `:78`
> (mobile-iphone) failed because of an outbox-claim lifetime bug unrelated to search
> (`docs/BACKLOG.md` #19), and `prompt-loop.spec.ts:116` (desktop-chromium, 2/3 runs) is the same
> unguarded-`applyPull` shape as `docs/BACKLOG.md` #18, now with a reproduction on `db.prompts`
> instead of `db.entries`. Item 18's own ~1-in-16 flake did not reproduce in these three runs —
> consistent with, but not proof of, the old serialization having been its trigger; item 18
> stays open. No assertion, timeout, or product line was changed to obtain these results.
>
> `just test-matrix` (the five device-matrix projects, same isolation since it shares
> `playwright.config.ts`) went from 8m12s to **3.4m, green** (183 passed, 12 skipped).
> `just drill-onboarding` stayed green (5 passed, 10.6s) — its first test still finds an
> un-bootstrapped `/setup`, confirming `makeInstance(0, 8174, 'drill-data')` and the `INSTANCES`
> table stayed disjoint (`e2e/harness.test.ts` pins this).
>
> The sequential `webServer` boot cost for 6 instances was ~20s (first uvicorn up at :40:40,
> sixth at :41:00) — real but small next to the ~10-minute cut in wall-clock.
>
> **What remains open:** the outbox-claim bug (#19) and the `applyPull` mirror race (#18,
> extended) are real product defects this change made visible rather than caused — see both
> entries for fix direction. CI stays at **1** worker
> (`e2e/instances.ts:34-38`): `ubuntu-latest` is 2 vCPUs total for a private repo, and giving
> each worker its own backend does not create vCPUs the runner doesn't have — parallelizing
> there would add contention, not remove it. `test-e2e` and `test-matrix` stay in
> `backend/tests/test_ci_workflow.py`'s `_OVER_CEILING` set: one comfortable run on this box does
> not establish they fit the 600s ceiling everywhere, and the ceiling is a hard kill either way.
>
> The analysis and the original `plan-feature` prompt below are kept as the record of what was
> asked and why.

`frontend/playwright.config.ts:89` pins `workers: process.env.CI ? 1 : 2`, with a long comment
explaining why: one uvicorn process serves the API and every SPA asset from a single SQLite
file, so at 8 workers the suite failed 19 of 193, at 4 it failed 2, at 2 it is green. The
`webServer` block boots exactly one backend on port 8173 with one `EVERTOLD_DATA_DIR`.

That cap was tuned when the suite was 193 tests. It is now **290** in `test-e2e` plus **195**
in `test-matrix`, and the times have grown with it: 15m18s and 8m12s. The config's own note
that "8 and 4 workers both took 4.8m … 2 workers finishes in 7.5m" is stale by roughly double.

The cap does not even buy stability. The measured run failed
`reactions.spec.ts:141` on `getByTestId('join-greeting')` at `e2e/viewer.ts:120` — a shared
helper, i.e. a spec dying in setup for a reason unrelated to what it asserts, which is exactly
the signature the config comment describes. `BACKLOG.md` item 18 independently documents the
same class from the product side (a pull-vs-local race, "flakes under parallel-worker load —
roughly 1 run in 16"), and lists three `ux-rules.spec.ts` failures that pass in isolation. So
some of this is genuine product raciness worth keeping, and some is pure infrastructure
contention manufacturing noise on top of it — and today they are indistinguishable, which is
the worst property of the current setup.

A flake costs a **15-minute re-run**, which is why the real cost of `just check` is bimodal at
~30 or ~45 minutes.

**Fix:** give each Playwright worker its own backend and its own data directory instead of
capping workers. Playwright exposes `test.info().parallelIndex` / `TEST_PARALLEL_INDEX` for
exactly this; the backend is already fully parameterised by `EVERTOLD_DATA_DIR`,
`EVERTOLD_PUBLIC_BASE_URL` and a port, and `global-setup.ts` already knows how to bootstrap an
instance. With per-worker isolation the worker count can rise to 8, which should take
`test-e2e` from ~15m to roughly 4–5m *and* remove the contention class of failure — leaving
`BACKLOG.md` #18's genuine race visible instead of buried in noise.

**Tradeoff:** this is the most implementation work in this document. `globalSetup` currently
bootstraps one Steward once, and its "the instance has spent its one bootstrap" assumption is
load-bearing in several places (see the `onboarding-drill` exclusion and its separate config) —
N instances means N bootstraps and a per-worker fixture handoff. It also multiplies local
resource use by the worker count. Worth sequencing *after* T2, which reduces how often anyone
runs this suite in the first place.

> **plan-feature prompt**
>
> Give each Playwright worker its own backend instance so `frontend/playwright.config.ts` can
> lift `workers` above 2.
>
> Today one uvicorn process on port 8173 with one `EVERTOLD_DATA_DIR` serves every worker, and
> `workers` is pinned to 2 (CI: 1) because of the resulting contention — see the long comment at
> `playwright.config.ts:70-89`. That cap was tuned at 193 tests; the suite is now 290 in
> `test-e2e` (measured 15m18s on 2026-09-05) and 195 in `test-matrix` (8m12s).
>
> The cap does not deliver stability either: that measured run failed `reactions.spec.ts:141`
> waiting on `getByTestId('join-greeting')` at `e2e/viewer.ts:120` — a shared helper failing in
> setup, the same contention signature the config comment describes. `docs/BACKLOG.md` item 18
> documents a genuine product-side race with the same symptom, so a goal of this work is to make
> infrastructure contention stop masquerading as product raciness.
>
> Use `TEST_PARALLEL_INDEX` / `test.info().parallelIndex` to give each worker its own port and
> its own `EVERTOLD_DATA_DIR`. The backend is already fully parameterised by
> `EVERTOLD_DATA_DIR`, `EVERTOLD_PUBLIC_BASE_URL` and a port, and by the rate-limit env vars the
> current `webServer` block already sets. The hard part is `e2e/global-setup.ts`: it bootstraps
> one Steward once, and "this instance has spent its one bootstrap" is assumed in several places
> — including why `onboarding-drill.spec.ts` needs its own `playwright.drill.config.ts`. Work
> out whether bootstrap becomes per-worker setup or stays global with per-worker seeding, and
> say which and why.
>
> Verify by running `just test-e2e` at the new worker count at least three times and reporting
> pass/fail and wall-clock for each; a single green run is not evidence on a suite with a known
> ~1-in-16 flake. Do not weaken any assertion or raise any timeout to make this pass — if a spec
> still fails with isolated backends, that is a real finding and belongs in `docs/BACKLOG.md`.

---

## P2 — Fixed overheads that can be removed without losing coverage

### T4. ~~The backend suite has no markers, so it cannot be sliced~~ — RESOLVED 2026-09-08

> **Resolved 2026-09-08.** `backend/pyproject.toml` now registers two markers: `ops` marks the tests whose subject is an ops artefact (`scripts/`, `ops/`, `docker-compose*.yml`, deploy config), and `slow` is a cost label only. `justfile` defines two new recipes: `just test-api-fast` runs the backend suite excluding `ops` tests (used by `just check-fast`); `just test-api-ops` runs only the `ops` tests serially (used in plan verification blocks when ops artefacts are touched). `just test-api` still runs everything. Two guard modules ensure drift does not recur: `backend/tests/test_pytest_markers.py` verifies that the `ops` marker exists and is applied to exactly the expected modules, and `backend/tests/test_ci_workflow.py`'s new assertions confirm `ops`-marked tests are not silently included in `check-fast`. The deliberate exclusion of `test_schemas_package.py` from the `ops` marker is documented in both: its subject is Python — `__all__` exports, import cycles, OpenAPI schema generation — not an ops artefact, per the T4 plan's Approach section.
>
> The `--ignore`-based simulation this plan's Measured data section used (before the guard modules existed) projected `test-api-fast` at ~97.06s/3303 tests and `test-api-ops` at ~122.21s/144 tests against a documented clean `test-api` baseline of 118.59s/3446 tests, 1 skipped. The actual marker-based selection, measured 2026-09-08 on the same 16-core Windows dev box after this plan's own two new guard test files landed: `test-api-fast` runs **65.93s-72.78s** (**3317** tests, 1 skipped — the extra 14 over the 3303 projection are this plan's own guard tests); `test-api-ops` runs **105.32s** serially (**144** tests, exactly as projected). The two slices partition cleanly: `--collect-only` confirms 144 + 3318 (3317 passed + 1 skipped) = **3462** = the unfiltered collection, with no test lost between them. `test-api` itself was not re-timed here (see below for why); the backend leg's saving on this run is real but should be read against the clean 118.59s baseline, not a same-day `test-api` figure. `just check-fast` passed end-to-end with these numbers. The larger, unconditional win is that `test-api-fast` cannot hit the MSYS/xdist `bash -n` timeout flake that the unfiltered `-n auto` run reproduced live on this box during this plan's own measurement: two `test_ops_compose.py` tests failed with `subprocess.TimeoutExpired` at the already-raised `timeout=30`, precisely the failure the `qa-boundary-tester-msys-bash-xdist-timeout` memory below describes.

There are no custom pytest markers anywhere in `backend/tests/` — only `parametrize`,
`usefixtures`, `skipif` and one `filterwarnings`. `pyproject.toml`'s `[tool.pytest.ini_options]`
declares none. Every run is therefore all-or-nothing, and plans work around it by naming
individual test files by hand in their `## Verification` blocks.

One group is disproportionately expensive. `test_nas_scripts_functional.py`,
`test_ops_compose.py`, `test_ops_deploy_scripts.py`, `test_nas_checkpoint_script.py` and
`test_schemas_package.py` together are **158 tests in 138.8s** — 4.6% of the test count for
**12.8% of the serial runtime**, at 0.88s/test against a 0.32s suite average. They are
subprocess-heavy (25 `subprocess.` call sites, plus `bash -n` syntax checks and a fresh-
interpreter import test that alone costs 13.8s) and they test shell scripts, compose files and
deploy scripts — artefacts that Python or Svelte feature work cannot break.

They are also a known flake source in exactly this configuration: the `qa-boundary-tester`
memory `qa-boundary-tester-msys-bash-xdist-timeout` records
`test_nas_update_script_and_smoke_script_are_syntactically_valid` timing out under `-n auto` on
this box from MSYS fork/exec contention, passing in isolation every time.

**Fix:** register markers in `pyproject.toml` and apply them — at minimum `ops` for that group.
`check-fast` (T2) deselects `ops`; `check-full` and CI run everything. Consider a `slow` marker
driven by the measured `--durations` list rather than by intuition.

**Tradeoff:** a change under `scripts/` or to compose files must remember to run the `ops` set.
Make that structural rather than remembered: CI runs the full suite unconditionally, so the
exposure is one push cycle, and a plan touching those paths should name the marker in its
Verification block.

> **plan-feature prompt**
>
> Add pytest markers to `backend/` so the suite can be sliced, and register them in
> `pyproject.toml`'s `[tool.pytest.ini_options]` (there are currently no custom markers at all —
> only `parametrize`, `usefixtures`, `skipif` and one `filterwarnings`).
>
> The concrete target is an `ops` marker for `tests/test_nas_scripts_functional.py`,
> `tests/test_ops_compose.py`, `tests/test_ops_deploy_scripts.py`,
> `tests/test_nas_checkpoint_script.py` and `tests/test_schemas_package.py`: measured
> 2026-09-05, that group is 158 tests in 138.8s — 4.6% of the tests for 12.8% of the 18m08s
> serial runtime, at 0.88s/test versus a 0.32s average. They shell out (25 `subprocess.` call
> sites) to check bash scripts, compose files and deploy scripts, which Python and Svelte feature
> work cannot break. They are also the known MSYS/xdist flake source recorded in the
> `qa-boundary-tester` memory `qa-boundary-tester-msys-bash-xdist-timeout`.
>
> Before settling the grouping, run `uv run pytest --durations=50` and use the measured numbers
> rather than intuition — if a `slow` marker is justified by that data, propose it too.
>
> Wire the markers into the justfile tiers (coordinate with T2 in `docs/TEST-PERFORMANCE.md` if
> that has landed): the fast tier deselects `ops`, the full tier and
> `.github/workflows/ci.yml` must keep running everything unconditionally. Document in
> `CLAUDE.md` § Workflow that a plan touching `scripts/`, `docker-compose*.yml` or deploy config
> names the `ops` set in its Verification block. Report before/after timings for both tiers.

### T5. ~~The device matrix re-runs locally what CI already runs nightly~~ — RESOLVED 2026-09-08

> **Resolved 2026-09-08.** The per-change half of this was already gone: T2 put `test-matrix`
> in `check-full` and never in `check-fast`, so `/implement-plan` has not run the device matrix
> since T2 landed. What remained was `check-full` re-running, on a developer's machine, the exact
> five-profile sweep `.github/workflows/e2e.yml`'s `device-matrix` leg runs every night. That
> duplicate is now gone: **`check-full`'s device-matrix leg is a new `just test-matrix-fast`**
> (`iphone-200pct` + `android-pixel-200pct`, **78 tests**), while **`just test-matrix` keeps all
> five profiles and stays the nightly leg**, unchanged. No spec was deleted and no assertion
> weakened — the three dropped profiles run every night at full strength, one push cycle behind
> at worst.
>
> Measured 2026-09-08 on the 16-core Windows dev box: `test-matrix-fast` runs **1.9m** (124s
> wall including `build-web`), **72 passed / 6 skipped**, green — against `test-matrix`'s 3.4m /
> 195 tests. So `check-full` drops from ~30 min to roughly **~25 min**, and the coverage it
> gives up is coverage the nightly job was already producing anyway.
>
> The 6 skips are worth reading rather than glossing: they are precisely the Chromium-only
> tests skipping on the WebKit half — `perf.spec.ts`'s three CDP-throttled bounds,
> `a11y.spec.ts`'s offline/service-worker check, and its two focus-ring/keyboard walks. That is
> the "one profile per engine" argument confirmed by measurement rather than asserted: a trim to
> `iphone-200pct` alone would silently take all six out of the local gate.
>
> **The per-profile evidence.** All five matrix profiles were introduced in one commit
> (`a88308d`, the elder-UX audit phase-1 plan); no commit message in the repo's history
> attributes a fix to a device profile, so the record that exists is `docs/UX-AUDIT.md`'s device
> table and findings list from audit phases 1–6:
>
> | Profile | Distinct finding? | Record |
> |---|---|---|
> | `iphone-200pct`, `android-pixel-200pct` | **yes — 2** | Finding 2 (blocker): the bottom bar's `flex-wrap` row put each tab on its own line and overflowed a 320px viewport sideways, leaving "My Journal" unreachable. Finding 4 (polish, ticketed): header + bottom bar consuming a 390×664 viewport. Neither reproduced on any other profile. |
> | `ipad` | no | "PASS — no problems apparent" (device table, 8/13/26). |
> | `laptop-small` | no | 37/37 green at 1366×768: "no reflow, no clipped tab bar, no axe violations at serious/critical" (8/14/26). |
> | `android-pixel` | no | No finding. Its one distinctive job is `perf.spec.ts`, which already runs on `desktop-chromium` in `test-e2e` under the same in-spec CDP 4× CPU / Fast-3G throttle; the profile changes viewport and UA, not the slow-device simulation. |
>
> That is the answer to "is a trimmed local subset worth keeping at all": **yes, but only the
> 200% pair.** They are the only profiles with a catch on record, and finding 2's regression
> lock (`ux-rules.spec.ts`'s "every tab stays on screen and clear of the content at any font
> scale") runs on every project but only reaches the layout state that failed at `fontScale:
> 2` — so no other project can stand in for them. `ux-rules.spec.ts` already says as much in
> its own comment on the horizontal-scroll test: "this is the test that earns the 200%-font
> projects their keep".
> One profile per engine is load-bearing rather than incidental: `perf.spec.ts` and
> `a11y.spec.ts`'s focus-ring walk both `test.skip` on WebKit, so `android-pixel-200pct` is what
> keeps those in the local pass and `iphone-200pct` is what keeps WebKit reflow in it.
> `laptop-small` is confirmed the weakest — never a finding, and the nearest of the five to
> `desktop-chromium`, which every push already exercises.
>
> **Kept honest structurally, not by memory.** `backend/tests/test_ci_workflow.py` gains two
> assertions: `test-matrix-fast`'s projects must be a *strict subset* of `test-matrix`'s (so a
> profile can never be trimmed locally without still being run nightly), and that subset must
> stay exactly the 200% pair. `test_e2e_workflow_runs_both_playwright_suites` already pinned
> e2e.yml's legs to `{test-e2e, test-matrix}` and still does, so the nightly job cannot quietly
> inherit the trim. `test-matrix-fast` is deliberately *not* in `_OVER_CEILING`: at 78 tests it
> fits inside `/implement-plan`'s 600s cap, so a plan touching shared layout or the bottom bar
> can name it in its `## Verification` block — which is new capability, not a loss.
>
> Where each project is expected to run is now written down in `frontend/playwright.config.ts`
> (above `auditOnly`, plus a note on each nightly-only project) and on the `test-matrix` /
> `test-matrix-fast` / `check-full` recipes in the `justfile`.

`test-matrix` runs `ux-rules`, `a11y` and `perf` across five extra device profiles: **195
tests, 8m12s**. Counting all seven Playwright projects, those three audit specs execute
**39 × 7 = 273 times**, against 106 × 2 = 212 executions for the entire functional suite. The
audit sweep is now larger than the functional coverage it supports.

`.github/workflows/e2e.yml` already runs `test-e2e` and `test-matrix` nightly as two parallel
matrix jobs. So the 8m12s spent locally is duplicating a run that happens anyway, on a machine
that is not the one the developer is waiting on.

**Fix:** drop `test-matrix` from the local default gate (it lands in `check-full` per T2, not in
the per-phase path) and rely on the nightly job, which is the arrangement the e2e workflow
already chose deliberately. If a local pass is still wanted, cut to the two profiles that
actually find distinct bugs — a 200% font-scale pass, where fixed-height controls clip their
labels, and one tablet width — and drop `laptop-small`, whose 1366×768 viewport is the least
likely of the five to reveal anything the desktop project does not.

**Tradeoff:** a11y and font-scale regressions are caught the next morning instead of the same
hour. Given the suite is *already* nightly-only in CI, removing the local duplicate loses
nothing that is not already lost; trimming profiles is the part that costs real coverage, so do
that only if the nightly job is kept at the full five.

> **plan-feature prompt**
>
> Remove the local duplication of the device matrix and decide what, if anything, should run
> on a developer's machine.
>
> `just test-matrix` runs `ux-rules.spec.ts`, `a11y.spec.ts` and `perf.spec.ts` across five
> device profiles: 195 tests, measured 8m12s on 2026-09-05. Across all seven Playwright
> projects those three specs execute 273 times, versus 212 executions for the whole functional
> suite. `.github/workflows/e2e.yml` already runs both `test-e2e` and `test-matrix` nightly as
> two parallel jobs, and its header comment explains the reasoning: "a gate that slow gets
> switched off."
>
> Take `test-matrix` out of the local per-change path (into the full tier from T2 in
> `docs/TEST-PERFORMANCE.md`, if that has landed) while keeping the nightly CI job at the full
> five profiles, so no coverage is actually lost. Then assess — with evidence from git history
> of which profiles have ever caught a distinct failure — whether a trimmed local subset is
> worth keeping at all; the 200% font-scale profiles are the strongest candidates and
> `laptop-small` (1366×768) the weakest.
>
> Update the `testMatch`/`auditOnly` comments in `frontend/playwright.config.ts` and the
> justfile recipe comments to reflect where each suite is expected to run, so the next person
> does not re-derive this. Do not delete any spec or weaken any assertion.

---

## P3 — Policy, not a defect

### T6. ~~Boundary tests hold a database fixture when the boundary is a pure function~~ — RESOLVED 2026-09-08

> **Resolved 2026-09-08.** The policy half was resolved 2026-09-05 in the agent definition
> itself (`~/.claude/agents/qa-boundary-tester.md` § Admission test): exhaustive cells on the
> pure function, one representative test per branch at the endpoint, with the anti-patterns
> named explicitly (pinning a known bug, hypothetical callers, stdlib semantics). The handoff
> carries a `QA mode:` (unit | wiring | race | review) that selects the layer up front.
>
> The remaining half — a `CLAUDE.md` § Workflow rule and a real demonstration — landed
> 2026-09-08. `CLAUDE.md` § Workflow now carries a **Test layering** bullet stating the same
> rule for `/implement-plan` Step 4 and any hand-written test: exhaustive cells on the pure
> function/model, one representative test per branch at the endpoint, with the anti-pattern
> (a multi-cell `parametrize` behind `client`) named explicitly.
>
> The demonstration: `backend/tests/test_admin_prompts.py` held 13 tests behind `client` +
> `app_db` asserting only on `PromptComposeIn`'s pure text-validation rule
> (`_strip_required_text` plus its 1–280 bound). Eleven relocated verbatim to a new pure module,
> `backend/tests/test_schemas_prompts.py`, which imports `PromptComposeIn` directly and asserts
> with `model_validate` — no `client`, no `db_session`, no fixture file. Two stayed at the
> endpoint: `test_compose_strips_surrounding_whitespace` (the wiring case — it proves the
> validator is actually bound to the route and the stripped value survives into the response
> body, which a schema-only test cannot catch) and `test_compose_rejects_blank_text` (the
> validation-rejection representative). The demonstration also **added** a branch that was
> missing before this change: `compose_journal_prompt` is `StewardDep`-guarded like the listing
> and fan-out routes, but had no authorisation-refusal test; `test_compose_rejects_a_non_steward`
> is that test, modelled on `test_api_admin_fanout_rejects_non_steward`.
>
> | Module | Before | After |
> |---|---|---|
> | `tests/test_admin_prompts.py` | 40 tests, 7.55s | 30 tests, 6.31s |
> | `tests/test_schemas_prompts.py` | — | 16 tests, 0.86s |
> | both, combined | 40 tests, 7.55s | 46 tests, 6.13s |
>
> The test count *rises* (40 → 46) while combined runtime *falls* (7.55s → 6.13s): this is a
> relocation plus a coverage gain (the added authorisation-refusal branch), not a deletion.
> Every cell asserted by the five deleted endpoint tests is asserted by a
> `test_schemas_prompts.py` test on the same input value.

A pure-function module (`tests/test_agemath.py`) runs 22 tests in 0.29s — **13ms/test**.
Fixture-backed modules run at 460–970ms/test (`test_admin_api.py`: 60 tests in 27.5s, ~85% of it
setup; `test_auth_sessions.py`: 100 tests in 96.8s). That is **40–70x** per assertion.

These are the pre-T1 figures the issue was originally diagnosed against, kept here as the
record of what was diagnosed (this document's convention, per T1/T3/T4/T5). T1 landed
2026-09-05, between the diagnosis and the fix, so the absolute numbers above no longer hold.
Re-measured 2026-09-08, `uv run pytest -q -p no:randomly`: `test_admin_prompts.py` runs at
**~189ms/test** (40 tests, 7.55s, before this plan's own thinning) against `test_agemath.py`'s
unchanged **~24ms/test** (22 tests, 0.54s) — the fixture constant fell 3–5x under T1. The
argument for this rule therefore rests on the surviving **~8–14x ratio**, not the pre-T1
40–70x absolutes: a matrix driven through `TestClient` and a real SQLite file still costs an
order of magnitude more per cell than the same matrix against the function, just a smaller one.

68% of backend test functions take a migrating fixture. T1 cut the constant, but it did not
change the shape: an exhaustive boundary matrix driven through a FastAPI `TestClient` and a
real SQLite file will always cost orders of magnitude more per cell than the same matrix driven
against the function under test.

This is the direct output of `/implement-plan` Step 5, whose agent is instructed to write "one
test per matrix cell" for every input dimension of recently-changed code. The instruction says
nothing about which layer to assert at, so the matrix is built wherever the changed function
happens to live — often behind an endpoint.

**Fix:** this is a workflow-instruction change, not a code change, and it should not be a
retro-fit of existing tests. Add a rule to `CLAUDE.md` § Workflow (which `qa-boundary-tester`
reads, per its Step 3) that the exhaustive cells of a boundary matrix belong on the pure
function, with the endpoint carrying one representative test per branch — validation rejection,
authorisation refusal, success — rather than the full matrix. Refactor existing tests only when
a module is being touched anyway.

**Tradeoff:** endpoint-level tests catch wiring bugs that pure-function tests cannot — a
validator that is correct but never called, a schema that drops a field. That is exactly why the
rule keeps one representative case per branch at the endpoint rather than removing endpoint
coverage. The risk is that "representative" gets interpreted loosely; the QA agent's own memory
directory already contains entries about vacuous passes, so the rule should be written with an
explicit anti-pattern rather than as a bare preference.

> **plan-feature prompt**
>
> Establish and document a layering rule for boundary tests, then apply it to the next module
> that is touched rather than retro-fitting the whole suite.
>
> Measured 2026-09-05: pure-function tests run at 13ms each (`tests/test_agemath.py`, 22 tests
> in 0.29s); tests holding a DB fixture run at 460–970ms each, ~85% of it fixture setup. 2014 of
> 2946 backend test functions request a migrating fixture. The backend test:source ratio is
> 2.6:1 (59.2k LOC of tests against 22.8k of source).
>
> The cause is `/implement-plan` Step 5: `~/.claude/agents/qa-boundary-tester.md` instructs the
> agent to write "one test per matrix cell" for every input dimension, and says nothing about
> which layer to assert at — so exhaustive matrices land behind endpoints whenever the changed
> function does.
>
> Add a rule to `CLAUDE.md` § Workflow (which that agent reads during its Step 3 stack
> detection) stating that exhaustive boundary cells belong on the pure function, while the
> endpoint keeps one representative test per branch — validation rejection, authorisation
> refusal, success. Write it with an explicit anti-pattern, not as a bare preference: endpoint
> tests exist to catch wiring bugs a pure-function test cannot (a correct validator that is
> never called, a schema that silently drops a field), so the rule must not read as permission
> to drop endpoint coverage.
>
> Then demonstrate it on one real module — pick a recently-touched one with a large
> parametrized matrix behind a `client` fixture, move the exhaustive cells down to the function
> under test, keep the per-branch endpoint tests, and report the before/after test count and
> module runtime. Coverage of every branch must be preserved; this is a relocation, not a
> deletion.
>
> Note for the plan: this interacts with T1 in `docs/TEST-PERFORMANCE.md`. If T1 has landed, the
> per-test constant is much lower and the argument rests on the ratio rather than the absolute
> numbers — re-measure before writing the rule.
>
> Do not touch `docs/BACKLOG.md` item 18 or any test that exists to reproduce a known race.

---

## Sequencing

T1 and T2 are independent of each other and of everything else; both are low-risk and both
should land before the next multi-phase feature, because T1 stops a cost that compounds per
migration and T2 makes the gate runnable at all. T4 was a small follow-on to T2 (the tiers need
something to deselect). T5 was likewise a follow-on to T2 — T2 had already taken the matrix out
of the per-change path, so T5 reduced to removing `check-full`'s duplicate of the nightly job
and settling, on evidence, which profiles a developer should still pay for. T3 is the
largest piece of work and is worth doing after T2, which reduces how often anyone runs the e2e
suite in the first place. T6 landed 2026-09-08: the rule is in `CLAUDE.md` § Workflow,
demonstrated on `test_admin_prompts.py` → `test_schemas_prompts.py`.

Doing T1 + T2 alone takes the per-phase verification loop from ~30 minutes to about
**4 minutes** — confirmed: `check-fast` was ~5m15s before T1, and with T1's `test-api` savings
(171.28s → 118.59s measured) it comes to an estimated ~3m49s — with no coverage lost — only
moved to pre-push and to CI runs that already happen.

## Deliberately not doing

- **Reducing `expect.timeout` or Playwright retries.** The 15s expect timeout is documented in
  `playwright.config.ts` as headroom over the editor's 1.2s autosave debounce under contention;
  a satisfied assertion returns immediately, so it costs nothing on a green run. Fix the
  contention (T3), not the timeout.
- **Lowering the argon2 work factor in tests.** `PasswordHasher()` defaults measure ~49ms to
  hash and ~50ms to verify, and only Steward passwords use it — with 75 password-related call
  sites across 19 files it is well under 10 seconds of the whole suite. Weakening a real
  security parameter for that is a bad trade, and the "burn a full verification so login timing
  stays flat" property in `auth/passwords.py` is worth keeping honest in tests.
- **Trimming the test suite for its own sake.** The 2.25:1 ratio is the return on the
  qa-boundary-tester workflow and is not itself a defect. T6 changes where new tests are
  written, not how many — demonstrably: its `test_admin_prompts.py` demonstration raised the
  module's test count from 40 to 46 while cutting its runtime from 7.55s to 6.13s.
