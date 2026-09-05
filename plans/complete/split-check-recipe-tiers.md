# Plan: Split `just check` into ceiling-sized verification tiers

## Context

`justfile:323` defines `check: lint-api test-api lint-web test-web test-e2e test-matrix audit`
and calls it the "Pre-commit gate". Measured end-to-end it is ~30 minutes, and `test-e2e` alone
is 15m18s. `~/.claude/hooks/implement_guard.py` denies `run_in_background: true` while an
`implement-checkpoint-*.md` is in flight and tells the caller to raise `timeout` instead — and
600000 ms is the Bash tool's hard maximum. So during `/implement-plan` and `/implement-queue`,
**every verification command must finish synchronously inside 600 seconds**, which `just check`
and `just test-e2e` cannot. The gate the justfile claims to run is unrunnable by the workflow
that is supposed to run it (`docs/TEST-PERFORMANCE.md` §T2), and every `## Verification` block
under `plans/complete/` has been hand-rolling its own narrower substitute — differently, every
time. This plan replaces that per-plan improvisation with three named tiers and makes the split
authoritative in `CLAUDE.md` § Workflow.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| The recipe being split, and every recipe it composes | `C:\Users\localuser\dev\evertold\justfile` (lines 322–323) |
| Anti-drift guard over justfile recipes + workflows (regex helpers `_RECIPE`, `_justfile_recipes`, `_invoked_recipes`, `_uncommented_lines`) | `C:\Users\localuser\dev\evertold\backend\tests\test_ci_workflow.py` |
| The push gate that must not get weaker | `C:\Users\localuser\dev\evertold\.github\workflows\ci.yml` |
| The nightly Playwright gate (both halves, full five device profiles) | `C:\Users\localuser\dev\evertold\.github\workflows\e2e.yml` |
| Why the two Playwright halves cannot share a server; `auditOnly` testMatch | `C:\Users\localuser\dev\evertold\frontend\playwright.config.ts` |
| Measured baseline, the 600s-ceiling analysis, and issue T2 itself | `C:\Users\localuser\dev\evertold\docs\TEST-PERFORMANCE.md` |
| Recipe table + "pre-commit gate" prose + CI section | `C:\Users\localuser\dev\evertold\README.md` (lines 85–121) |
| Workflow rules `/implement-plan` and qa-boundary-tester read | `C:\Users\localuser\dev\evertold\CLAUDE.md` § Workflow |
| Running list of gotchas future plans must know | `C:\Users\localuser\dev\evertold\docs\plan-notes.md` |
| Variadic-args idiom (`set positional-arguments := true`, forward with `"$@"`) | `justfile:3–7`, and `demo *args:` / `ckpt-save name *args:` as worked examples |

## Approach

Three tiers, each sized by where it runs rather than by what it covers:
`check-fast` (`lint-api test-api lint-web test-web`, ~5m15s) is the agent-and-per-change gate;
`check-e2e-smoke +specs` runs Playwright against a caller-named spec list on the same two
projects `test-e2e` pins; `check-full` is today's `check`, verbatim and unchanged in coverage,
for a human at a terminal before pushing. `check` survives as a one-line alias for `check-full`
— `backend/tests/test_ci_workflow.py::test_justfile_recipes_parse` pins the name, `README.md`
and `docs/UX-AUDIT.md` reference it in prose, and the alias keeps every one of those true with
no edit and no coverage change.

`ci.yml` keeps invoking its five recipes individually and is not otherwise touched: the tiers
exist because of a *local* 600s ceiling that a GitHub runner does not have, and
`test_ci_workflow_runs_the_local_gate` asserts an exact invoked-recipe set that must not move.
The one ci.yml edit is a full-line comment (dropped by `_uncommented_lines`, so invisible to
that assertion) explaining the relationship.

Rejected: pointing `ci.yml` at `just check-fast` — it would collapse the two parallel jobs into
one and change the asserted recipe set, i.e. change what an existing test asserts. Also
rejected: a narrow `test-api-only +tests` pytest tier. `test-api` already fits the ceiling at
34% of budget, so such a recipe would buy iteration convenience while competing with
`check-fast` for the "what does Step 4 run" authority this change exists to establish.

## Implementation Steps

**Model profile:** 0 opus · 5 sonnet · 0 haiku

### Step 1 — Replace the `check` recipe with the three tiers

**Model:** sonnet — one file, exact content given, and `just --list` catches a syntax error.

In `C:\Users\localuser\dev\evertold\justfile`, replace the final two lines (322–323):

```
# Pre-commit gate (extended in later phases)
check: lint-api test-api lint-web test-web test-e2e test-matrix audit
```

with exactly this block (keep it as the last thing in the file):

```
# --- Verification tiers ------------------------------------------------------------------
# Three tiers, sized by what can actually finish where they run. `~/.claude/hooks/
# implement_guard.py` denies backgrounding while an /implement-plan checkpoint is in flight and
# tells the caller to raise `timeout` instead — and 600000 ms is the Bash tool's hard maximum.
# So an agent-run gate has a hard 10-minute ceiling per command; a human at a terminal has
# none. Measured 2026-09-05 on the 16-core Windows dev box: lint-api ~1s, test-api 3m24s,
# lint-web 1m13s, test-web 36s, build-web ~20s, test-e2e 15m18s, test-matrix 8m12s, audit ~45s.
# The full analysis is docs/TEST-PERFORMANCE.md §T2; backend/tests/test_ci_workflow.py keeps
# these three definitions from drifting back over the ceiling.

# The per-change gate: both stacks' lint and unit tests, no browser. ~5m15s, comfortably inside
# the 600s ceiling, so this is what /implement-plan Step 4 and the qa-boundary-tester handoff
# run (CLAUDE.md §Workflow). Same four recipes ci.yml runs on every push, in the same order:
# lint before tests, so formatting drift fails in seconds instead of after four minutes.
check-fast: lint-api test-api lint-web test-web

# Playwright, narrowed to the specs a change actually touches:
#   just check-e2e-smoke e2e/revoke.spec.ts e2e/auth.spec.ts
# This is what every `## Verification` block under plans/complete/ was hand-rolling as a bare
# `npx playwright test <specs>`. The difference is that the two projects are pinned here exactly
# as `test-e2e` pins them: bare `npx playwright test` runs all seven projects, so an audit spec
# (ux-rules / a11y / perf) handed to it silently fans out across the five device-matrix profiles
# too — 3.5x the work for the same assertions, and the contention `test-e2e`'s comment above
# describes. Budget ~3s per test per project plus ~20s for build-web, and keep the list short
# enough to stay under 600s: roughly three functional specs, or one audit spec.
#
# At least one spec is required (`+specs`, not `*specs`) on purpose — with no argument Playwright
# runs the whole suite, which is the 15-minute command this tier exists to avoid. Arguments reach
# Playwright verbatim, so `-g` filters and other flags work too; note that an extra `--project=`
# *adds* a project rather than replacing the two below.
check-e2e-smoke +specs: build-web
    cd frontend && npx playwright test --project=desktop-chromium --project=mobile-iphone "$@"

# The whole gate, ~30 minutes: everything in check-fast plus both Playwright halves and the
# dependency audit. This is the human's pre-push gate — it cannot complete inside
# /implement-plan's 600s ceiling and must not be attempted from there. Coverage is deliberately
# identical to what `check` has always been, and ci.yml (per push) plus e2e.yml (nightly)
# together enforce the same set on the server.
check-full: lint-api test-api lint-web test-web test-e2e test-matrix audit

# The historical name, kept as an alias: README.md, docs/UX-AUDIT.md and several completed plans
# say `just check`, and backend/tests/test_ci_workflow.py pins the name. An alias keeps all of
# them true without changing a single assertion or one minute of coverage.
check: check-full
```

Load-bearing details, all already established by this file and verified against it:

* `set positional-arguments := true` (line 7) is what makes `"$@"` in `check-e2e-smoke` expand
  to the caller's real, individually-quoted arguments. Do **not** interpolate `{{specs}}` — the
  header comment at lines 3–6 explains that it splices unquoted text for the shell to re-split.
* `check-e2e-smoke +specs: build-web` is `name params: dependencies` — parameters before the
  colon, dependencies after. `build-web` is a dependency, not an argument, and takes none.
* `check: check-full` is a recipe with a dependency and an empty body. That is valid `just`;
  do not add an indented line under it.
* Recipe declarations must stay at column 0 with a single tab/4-space indented body — the guard
  in Step 2 and `_RECIPE` in `test_ci_workflow.py` both anchor on that.

### Step 2 — Guard the tier definitions in `test_ci_workflow.py`

**Model:** sonnet — new tests in an existing, heavily-commented module; `just test-api` verifies.

Append to `C:\Users\localuser\dev\evertold\backend\tests\test_ci_workflow.py`, after the existing
"Regex-boundary coverage" block, keeping the module's docstring-heavy house style. Add the two
module-level constants next to the existing regexes near the top of the file (after
`_FORBIDDEN_DIRECT_COMMANDS`), and the helper + tests at the end.

Constants and helper:

```python
# A recipe declaration split into its parameters (before the `:`) and its dependencies (after).
# `check-e2e-smoke +specs: build-web` therefore yields deps `["build-web"]`, not `["+specs"]`.
# Only bare dependency names are understood: `just` also allows `(dep arg)` call syntax, which
# nothing in this justfile uses — test_recipe_dependencies_parse pins that assumption.
_RECIPE_LINE = re.compile(
    r"^(?P<name>[a-z][a-z0-9-]*)(?:\s+[^:\n]*)?:(?P<deps>[^\n]*)$",
    re.MULTILINE,
)

# Recipes no agent-run tier may reach, transitively or otherwise. Each is minutes long on its
# own (test-e2e 15m18s, test-matrix 8m12s as of 2026-09-05) and `implement_guard.py` kills any
# single Bash command at 600s while a plan checkpoint is in flight.
_OVER_CEILING = frozenset({"test-e2e", "test-matrix", "check", "check-full", "drill-onboarding"})


def _recipe_deps() -> dict[str, list[str]]:
    """Every recipe name in the justfile mapped to its declared dependencies, in order."""
    text = JUSTFILE.read_text(encoding="utf-8")
    return {
        match["name"]: match["deps"].split()
        for match in _RECIPE_LINE.finditer(text)
        if match["name"] != "set"
    }


def _transitive_deps(name: str, deps: dict[str, list[str]]) -> set[str]:
    """Every recipe reachable from `name`, excluding `name` itself. Cycle-safe."""
    seen: set[str] = set()
    stack = list(deps.get(name, []))
    while stack:
        current = stack.pop()
        if current in seen:
            continue
        seen.add(current)
        stack.extend(deps.get(current, []))
    return seen
```

Tests (each needs a docstring saying what breaks if it fails):

1. `test_recipe_dependencies_parse` — the anti-vacuity guard for `_RECIPE_LINE`, mirroring
   `test_justfile_recipes_parse`'s role for `_RECIPE`. Assert `len(_recipe_deps()) >= 30`, that
   its key set equals `_justfile_recipes()`, and pin two known edges that are not this plan's
   own: `_recipe_deps()["check-ops"] == ["compose-check", "prod-profile-check", "smoke"]` and
   `_recipe_deps()["test-e2e"] == ["build-web"]`.
2. `test_verification_tiers_exist` — `{"check-fast", "check-e2e-smoke", "check-full", "check"}`
   is a subset of `_justfile_recipes()`.
3. `test_check_is_an_alias_for_check_full` — `_recipe_deps()["check"] == ["check-full"]`. The
   name is load-bearing in README.md, docs/UX-AUDIT.md and completed plans; the alias is what
   keeps them true.
4. `test_check_full_still_runs_the_whole_gate` — `_recipe_deps()["check-full"] == ["lint-api",
   "test-api", "lint-web", "test-web", "test-e2e", "test-matrix", "audit"]`. Tiering was allowed
   to change *where* coverage runs, never to delete any.
5. `test_check_fast_stays_inside_the_600s_ceiling` — `_recipe_deps()["check-fast"] ==
   ["lint-api", "test-api", "lint-web", "test-web"]`, and
   `_transitive_deps("check-fast", deps) & _OVER_CEILING == set()`. The failure message must
   name `implement_guard.py`'s 600s cap so the next editor understands the constraint rather
   than "fixing" the test.
6. `test_check_e2e_smoke_requires_a_spec_and_pins_both_projects` — read the justfile text and
   assert it contains `"check-e2e-smoke +specs: build-web"` (a `*specs` variant would let a
   bare invocation run the entire 15-minute suite) and that the recipe's body line contains
   both `--project=desktop-chromium` and `--project=mobile-iphone` and ends with `"$@"`.
7. `test_recipe_line_regex_reads_params_and_deps_apart` — synthetic-text boundary test in the
   style of the existing block: feed `_RECIPE_LINE` the literal string
   `'check-e2e-smoke +specs: build-web\n    cd frontend && npx playwright test "$@"\n'` and
   assert the match yields name `check-e2e-smoke` and deps `["build-web"]`, proving the
   parameter list is not mistaken for a dependency and the indented body line is ignored.

Do not modify any existing test in this file.

### Step 3 — Point `CLAUDE.md` § Workflow at the tiers

**Model:** sonnet — small file, but this is the text that decides what every future plan run does.

In `C:\Users\localuser\dev\evertold\CLAUDE.md`, replace the `# Workflow` section's first two
bullets, leaving the `Keep README.md, .env.example, and docs/ current…` bullet untouched:

```markdown
# Workflow

- Tests: `pytest` (backend, `-n auto` for full runs once the suite is subprocess/IO-bound),
  Vitest (frontend units: sync/outbox logic, template personalization preview), Playwright
  (e2e including offline-mode and iPhone-viewport scenarios).
- **Verification tiers** (defined in `justfile`, rationale in `docs/TEST-PERFORMANCE.md` §T2):
  `just check-fast` is lint + unit tests on both stacks (~5 min, no browser);
  `just check-e2e-smoke <specs>` runs Playwright against named specs only;
  `just check-full` (alias: `just check`) is the whole ~30-minute gate.
- `/implement-plan` Step 4 and the qa-boundary-tester handoff run **`just check-fast`**, plus
  **`just check-e2e-smoke <specs>`** naming the specs the change could break. Never
  `just check-full`, `just test-e2e` or `just test-matrix` from inside a plan run: backgrounding
  is denied while a plan checkpoint is in flight and a synchronous Bash call is capped at 600s,
  so those are killed before they finish, with no result. `just check-full` is the human's
  pre-push gate.
- A plan's `## Verification` block should name these tiers rather than hand-rolling raw
  `uv run pytest` / `npx playwright test` invocations; add narrow commands only for a spec or
  test file the tiers do not reach.
- After code changes, hand verification to the qa-boundary-tester agent per user-global
  workflow; trivial edits just build + test.
```

### Step 4 — Update `README.md` where it documents the gate

**Model:** sonnet — three separate edits in one file, exact replacement text supplied.

In `C:\Users\localuser\dev\evertold\README.md`:

**(a)** Replace the single recipe-table row at line 106 —
``| `just check` | Pre-commit gate: lint + tests, both stacks (extended in later phases) |`` —
with four rows, keeping the table's existing column shape:

```markdown
| `just check-fast` | Per-change gate: `lint-api` + `test-api` + `lint-web` + `test-web` (~5 min, no browser) |
| `just check-e2e-smoke <specs>` | Playwright against named specs only, desktop + iPhone (e.g. `just check-e2e-smoke e2e/auth.spec.ts`) |
| `just check-full` | The whole gate: `check-fast` + `test-e2e` + `test-matrix` + `audit` (~30 min) |
| `just check` | Alias for `just check-full` |
```

**(b)** Replace the two prose lines at 108–109 (`just check` is the pre-commit gate — run it
before every commit; it must be green with zero warnings.) with:

```markdown
The gate comes in tiers, sized by how long a command can run where it runs:

- **`just check-fast`** (~5 minutes) — both stacks' lint and unit tests, no browser. Run it
  after every change; it is what `/implement-plan` Step 4 and the qa-boundary-tester handoff
  run, and it is the same set `ci.yml` enforces on every push.
- **`just check-e2e-smoke <specs>`** — Playwright, narrowed to the specs a change touches, for
  changes a browser can break.
- **`just check-full`** (~30 minutes; `just check` is an alias) — everything, including both
  Playwright halves and the dependency audit. Run it before pushing; it must be green with zero
  warnings.

`check-full` is deliberately the human's tier. An agent running `/implement-plan` cannot issue a
Bash command longer than 600 seconds, which is the whole reason the tiers exist — see
[`docs/TEST-PERFORMANCE.md`](docs/TEST-PERFORMANCE.md) §T2.
```

**(c)** In the "Continuous integration" table, extend the `ci.yml` row's "What it runs" cell so
it ends with: `Together those four checks are exactly \`just check-fast\`, named individually
here so a failure says which one failed and the two jobs stay parallel.` Leave the `e2e.yml`
row and the paragraph beginning "Every step invokes a **`just` recipe**" unchanged — the alias
keeps its reference to `just check` accurate.

### Step 5 — Close T2 in `docs/TEST-PERFORMANCE.md`, add the baseline row, note it for future plans

**Model:** sonnet — three docs, each edit exactly specified.

**(a)** `C:\Users\localuser\dev\evertold\docs\TEST-PERFORMANCE.md`: immediately below the
`### T2. \`just check\` exceeds /implement-plan's hard 600s command ceiling by 3x` heading
(line 134), insert:

```markdown
> **Resolved 2026-09-05.** `justfile` now defines `check-fast` (lint + unit tests, both stacks,
> ~5m15s), `check-e2e-smoke <specs>` (Playwright on a named spec list, both functional
> projects) and `check-full` (the former `check`, coverage unchanged; `check` is now an alias
> for it). `CLAUDE.md` § Workflow points `/implement-plan` Step 4 and the qa-boundary-tester
> handoff at `check-fast` + `check-e2e-smoke`. `.github/workflows/ci.yml` is unchanged and
> still enforces the full set. `backend/tests/test_ci_workflow.py` guards the tier definitions
> against drifting back over the ceiling. The analysis below is kept as the record of why.
```

Leave the rest of T2 — including its `plan-feature prompt` block — intact; issue numbers and
their reasoning are permanent in this document. Do not change the "Next issue number: T7" line.

**(b)** In the same file's "Measurement baseline" table, insert a row directly above the
`| **\`just check\` total** | **~30 min** | …` row:

```markdown
| **`check-fast` total** | **~5m15s** | the tier `/implement-plan` runs; 52% of the 600s ceiling |
```

**(c)** `C:\Users\localuser\dev\evertold\docs\plan-notes.md`: append a bullet in the file's existing
style (bold lead sentence, then the mechanism, then a parenthetical source):

```markdown
- **A plan's `## Verification` block names a justfile tier, not a hand-rolled command line:
  `just check-fast` for lint + unit tests on both stacks, `just check-e2e-smoke <specs>` for
  the Playwright specs the change can break, and narrow `uv run pytest tests/test_x.py` only
  for a file those tiers do not reach.** `just check-full` (and `just test-e2e`, and
  `just test-matrix` on a slow day) cannot complete inside the 600s cap `implement_guard.py`
  imposes on a synchronous Bash call while a plan checkpoint is in flight — an agent that tries
  burns ten minutes and gets a timeout instead of a result. Before this split every completed
  plan re-decided its own scope, which is why no two `## Verification` blocks under
  `plans/complete/` agree. (`docs/TEST-PERFORMANCE.md` §T2)
```

**(d)** `C:\Users\localuser\dev\evertold\.github\workflows\ci.yml`: extend the existing comment
block above the `extractions/setup-just@v4` step (currently two lines beginning "Every check
below runs through `just`") by appending these **full-line** comment lines:

```yaml
      #
      # These recipes are the same ones `just check-fast` composes locally, named individually
      # here so a failed step says which check failed and so the backend and frontend jobs stay
      # parallel. The tiers in the justfile exist for the 600s ceiling on a local agent run
      # (docs/TEST-PERFORMANCE.md §T2); CI's coverage is unchanged by them.
```

Two constraints on this edit, both enforced by tests that must not change:
`test_ci_workflow_runs_the_local_gate` asserts ci.yml's invoked recipe set is exactly
`{lint-api, test-api, lint-web, test-web, build-web}` — `_uncommented_lines` drops full-line
comments, so the words "check-fast" above are invisible to it, but the same words in a
*trailing* comment on a `run:` line would not be. And
`test_workflows_never_invoke_a_check_command_directly` searches comments verbatim, so no raw
`uv run pytest` / `npm run …` / `npx playwright test` string may appear in the new text.
No `run:` line, `job`, `step` or `timeout-minutes` in either workflow changes.

## Tests

All new tests land in `C:\Users\localuser\dev\evertold\backend\tests\test_ci_workflow.py`, which has
no fixtures — it reads `JUSTFILE` and `WORKFLOW_DIR` from `REPO_ROOT` at module scope.

| Test name | Setup | Expected |
|---|---|---|
| `test_recipe_dependencies_parse` | Real justfile via `_recipe_deps()` | ≥30 entries; key set equals `_justfile_recipes()`; `check-ops` → `["compose-check", "prod-profile-check", "smoke"]`; `test-e2e` → `["build-web"]` (anti-vacuity — every test below builds on this parser) |
| `test_verification_tiers_exist` | Real justfile | `{"check-fast", "check-e2e-smoke", "check-full", "check"} <= _justfile_recipes()` |
| `test_check_is_an_alias_for_check_full` | Real justfile | `_recipe_deps()["check"] == ["check-full"]` — happy path for the name README, UX-AUDIT and completed plans depend on |
| `test_check_full_still_runs_the_whole_gate` | Real justfile | deps equal the seven gate recipes in order; a dropped one fails loudly rather than silently shrinking coverage |
| `test_check_fast_stays_inside_the_600s_ceiling` | Real justfile + `_transitive_deps` | deps are exactly the four lint/unit recipes, and nothing in `_OVER_CEILING` is reachable — edge case: a *transitively* added `test-e2e` (e.g. via `build-web`'s neighbours) is caught, not just a direct one |
| `test_check_e2e_smoke_requires_a_spec_and_pins_both_projects` | Raw justfile text | contains `check-e2e-smoke +specs: build-web`; body pins both `--project=` flags and forwards `"$@"` — edge case: `*specs` (a bare invocation running all 290 tests) must fail |
| `test_recipe_line_regex_reads_params_and_deps_apart` | Synthetic two-line string | name `check-e2e-smoke`, deps `["build-web"]` — edge case: `+specs` is a parameter, not a dependency, and the indented body line never matches a declaration |

No existing assertion changes, and no test's expectations are relaxed.

## Verification

Project commands, from `CLAUDE.md` § Workflow and the recipes themselves. Run from the repo
root, `C:\Users\localuser\dev\evertold`:

```
just --list
just -n check
just -n check-fast
cd backend && uv run pytest tests/test_ci_workflow.py -x -q
just lint-api
just check-fast
just check-e2e-smoke e2e/health.spec.ts
```

* `just --list` must print `check-fast`, `check-e2e-smoke +specs`, `check-full` and `check` with
  their doc comments — it fails outright on a justfile syntax error, so it is the cheapest first
  check after Step 1.
* `just -n check` (dry run) must expand through `check-full` and print the same seven recipes'
  command lines it printed before this change — that is the coverage-unchanged proof.
* `just test-api` runs `cd backend && uv run pytest -x -q -n auto`; the scoped
  `uv run pytest tests/test_ci_workflow.py -x -q` above is the fast loop while iterating on
  Step 2. Run the full `just check-fast` once at the end anyway: it is both the gate and the
  thing under test, and it is what proves the new tier itself completes green.
* `just check-e2e-smoke e2e/health.spec.ts` is the live proof that `"$@"` forwards arguments and
  that `build-web` runs first. Expect a small run against two projects, roughly a minute after
  the ~20s build — **time it**, since the tier's whole claim is that it fits inside 600s.
* `just check-e2e-smoke` with **no** argument must fail immediately with just's
  "Recipe `check-e2e-smoke` got 0 arguments but takes at least 1", not start Playwright.
* Do not hand-fix formatting — `just fix-api` and `just fix-web` own that.

Manual, human-only, not from inside the plan run: `just check-full` in a terminal, once, to
confirm the alias chain resolves and the full gate is still green. It takes ~30 minutes and will
be killed if attempted under `/implement-plan`'s 600s cap — which is the fact this plan exists
to encode.

Deliberately untouched, and worth confirming stayed that way: `.github/workflows/e2e.yml`,
`frontend/playwright.config.ts`, every `## Verification` block under `plans/complete/`, and
`docs/UX-AUDIT.md`'s references to `just check` (still accurate through the alias).
`docs/TEST-PERFORMANCE.md` §T5 — dropping `test-matrix` from the local path — is a separate
issue with its own plan-feature prompt; this plan only puts `test-matrix` where T5 says it
belongs (`check-full`, off the per-phase path) and does not trim any device profile.
