# Plan: GitHub Actions CI pipeline

## Context

The repo has **no CI at all** — `.github/` does not exist and no pre-commit hooks are
installed, so every safety net (ruff, svelte-check, pytest, Vitest) only runs when a
developer or agent remembers to type `just check`. For a project built by sequenced agent
sessions, that is exactly the class of regression CI is cheapest at catching: a change made
in a file the agent never read. This plan adds a push/PR workflow (backend lint+tests,
frontend lint+typecheck+unit+build) and a separate nightly/manual Playwright workflow, both
of which invoke the **existing `just` recipes** rather than re-typing the commands — so CI
and `just check` cannot drift by construction. Origin: `docs/ENGINEERING-IMPROVEMENTS.md`
§2.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Single source of truth for every check command | `justfile` (recipes `lint-api`, `test-api`, `lint-web`, `test-web`, `build-web`, `test-e2e`, `test-matrix`) |
| Backend lock file (uv cache key) | `backend/uv.lock`; Python pin in `backend/.python-version` (`3.13`) |
| Frontend lock file (npm cache key) | `frontend/package-lock.json`; `npm ci` runs the `prepare` script (`svelte-kit sync`) |
| Playwright projects + webServer (needs `uv` on PATH) | `frontend/playwright.config.ts` — `webServer.command` shells `uv run --project ../backend alembic … && uv run --project ../backend uvicorn …` |
| Repo-root-reaching pytest precedent | `backend/tests/test_ops_compose.py` — `REPO_ROOT = Path(__file__).resolve().parents[2]` |
| Recipe table to document new workflows against | `README.md` § `Task recipes` (line 63) and § `Development` (line 47, "Node 24+") |
| Improvement-queue "DONE" convention | `docs/ENGINEERING-IMPROVEMENTS.md` § 1 header — `## N. Title — DONE (YYYY-MM-DD)` plus a paragraph on what actually landed |

## Approach

**CI calls `just`, never the raw commands.** The request is "mirror the exact commands the
justfile uses so CI and local runs cannot drift" — the only way to make that structural
rather than aspirational is for the workflow steps to be `run: just lint-api` etc., with
`just` installed on the runner. Re-typing `uv run ruff check src tests alembic` into YAML
would reintroduce the drift the request is trying to eliminate. This is then *enforced* by a
new pytest (`test_ci_workflow.py`, modelled on `test_ops_compose.py`) that fails if any
workflow ever invokes a check command directly, or names a `just` recipe that does not
exist.

Two workflows: `ci.yml` (push to `main` + all `pull_request` + `workflow_dispatch`) with two
parallel jobs, and `e2e.yml` (nightly cron + `workflow_dispatch`) with a two-leg matrix
running `just test-e2e` and `just test-matrix`. Splitting the e2e suites off keeps the push
gate at a few minutes; the two legs are the same split `playwright.config.ts` already
documents (functional suite on desktop-chromium + mobile-iphone; audit specs on the device
matrix) and they must not share one uvicorn/SQLite server, which separate runners guarantee.

Two consequences worth stating up front, both accepted deliberately:

- `just test-api` is `pytest -x -q -n auto`. `-x` means CI stops at the first failing test
  and reports one failure, not the full list. **Mirroring exactly is the explicit
  requirement**, so the recipe is used as-is; if the one-failure-at-a-time report ever
  becomes the bottleneck, change it in the `justfile` so local and CI move together.
- Job step order in the frontend job matches `just check`'s order (lint → unit → build).
  `prettier --check .` is not scoped away from `frontend/build/`, so lint must stay ahead of
  build. (Verified: the current build output happens to be Prettier-clean, so this is a
  robustness note, not a live bug.)

Rejected: re-typing commands into YAML (drift); one combined workflow with the e2e suite
gated behind `if: github.event_name == 'schedule'` (harder to read, and a dispatch run then
re-runs the whole gate); `taiki-e/install-action@just` (fine as a fallback, but
`extractions/setup-just` is the action `just`'s own manual documents).

Action majors are current as of 2026-08: `actions/checkout@v6`, `actions/setup-node@v6`,
`astral-sh/setup-uv@v10`, `actions/upload-artifact@v7`, `extractions/setup-just@v4`.

## Implementation Steps

**Model profile:** 1 opus · 3 sonnet · 2 haiku — assumes `/implement-plan` runs on Sonnet;
the `opus` step escalates to a subagent, the two `haiku` doc steps batch into one.

---

### Step 1 — Create `.github/workflows/ci.yml`

**Model:** sonnet — new file, fully specified, but the cache/permissions wiring wants a
careful eye.

Create `c:\Users\localuser\dev\evertold\.github\workflows\ci.yml` with exactly this content:

```yaml
name: CI

# Push is scoped to `main` so a PR branch does not run the gate twice (once for the push,
# once for the pull_request event). `pull_request` is unscoped: every PR gets gated no
# matter what it targets.
on:
  push:
    branches: [main]
  pull_request:
  workflow_dispatch:

permissions:
  contents: read

# A new push to the same ref supersedes the old run. Safe here because nothing in this
# workflow deploys or publishes — it only reads and reports.
concurrency:
  group: ${{ github.workflow }}-${{ github.ref }}
  cancel-in-progress: true

jobs:
  backend:
    name: Backend (lint + tests)
    runs-on: ubuntu-latest
    timeout-minutes: 25
    steps:
      - uses: actions/checkout@v6

      # Every check below runs through `just`, never the raw command, so this workflow and
      # `just check` cannot drift. backend/tests/test_ci_workflow.py enforces that.
      - uses: extractions/setup-just@v4

      - uses: astral-sh/setup-uv@v10
        with:
          enable-cache: true
          cache-dependency-glob: backend/uv.lock
          # uv installs the interpreter itself, from backend/.python-version (3.13).
          python-version-file: backend/.python-version

      # `uv run` would sync implicitly, but --locked makes a stale uv.lock fail here with a
      # clear message instead of silently resolving something the lock file never pinned.
      - name: Install backend dependencies
        working-directory: backend
        run: uv sync --locked

      - name: Lint (ruff check + ruff format --check, src tests alembic)
        run: just lint-api

      # `just test-api` is `pytest -x -q -n auto`: -x is deliberate, mirroring the local
      # gate exactly. CI therefore reports the first failure, not all of them.
      - name: Tests
        run: just test-api

  frontend:
    name: Frontend (lint + typecheck + unit + build)
    runs-on: ubuntu-latest
    timeout-minutes: 25
    steps:
      - uses: actions/checkout@v6

      - uses: extractions/setup-just@v4

      - uses: actions/setup-node@v6
        with:
          # One pin for CI and `nvm use` alike — see frontend/.nvmrc.
          node-version-file: frontend/.nvmrc
          cache: npm
          cache-dependency-path: frontend/package-lock.json

      # `npm ci` runs the `prepare` script (`svelte-kit sync`), which generates the
      # ./.svelte-kit types that eslint and svelte-check both read.
      - name: Install frontend dependencies
        working-directory: frontend
        run: npm ci

      - name: Lint + typecheck (prettier --check, eslint, svelte-check)
        run: just lint-web

      - name: Unit tests (Vitest)
        run: just test-web

      # Last, mirroring `just check`'s order: `prettier --check .` is not scoped away from
      # frontend/build, so linting must happen before the build output exists.
      - name: Build the SPA
        run: just build-web
```

---

### Step 2 — Create `.github/workflows/e2e.yml`

**Model:** sonnet — new file, fully specified; the browser install and artifact scoping are
the parts to get right.

Create `c:\Users\localuser\dev\evertold\.github\workflows\e2e.yml` with exactly this content:

```yaml
name: E2E

# Deliberately not on push: the two Playwright suites run for tens of minutes and a gate
# that slow gets switched off. Nightly, plus on demand from the Actions tab.
on:
  schedule:
    # 07:17 UTC — off the hour, since GitHub's scheduler queues heavily on round times.
    - cron: '17 7 * * *'
  workflow_dispatch:

permissions:
  contents: read

# Not cancel-in-progress: a nightly run that gets superseded by a manual dispatch should
# still finish, since its result is the only signal these suites produce.
concurrency:
  group: ${{ github.workflow }}-${{ github.ref }}
  cancel-in-progress: false

jobs:
  playwright:
    name: Playwright (${{ matrix.suite }})
    runs-on: ubuntu-latest
    timeout-minutes: 60
    strategy:
      # Each leg is an independent signal; one red suite must not hide the other's result.
      fail-fast: false
      matrix:
        include:
          # The functional suite: desktop-chromium + mobile-iphone.
          - suite: functional
            recipe: test-e2e
          # The device matrix: ux-rules + a11y across iPad, Android, laptop-small and the
          # 200% font-scale passes. Separate runner on purpose — playwright.config.ts
          # documents why these two halves must not share one uvicorn + SQLite server.
          - suite: device-matrix
            recipe: test-matrix
    steps:
      - uses: actions/checkout@v6

      - uses: extractions/setup-just@v4

      # Needed even though this is the frontend suite: playwright.config.ts's webServer
      # shells `uv run --project ../backend` to migrate and serve the API.
      - uses: astral-sh/setup-uv@v10
        with:
          enable-cache: true
          cache-dependency-glob: backend/uv.lock
          python-version-file: backend/.python-version

      - name: Install backend dependencies
        working-directory: backend
        run: uv sync --locked

      - uses: actions/setup-node@v6
        with:
          node-version-file: frontend/.nvmrc
          cache: npm
          cache-dependency-path: frontend/package-lock.json

      - name: Install frontend dependencies
        working-directory: frontend
        run: npm ci

      # chromium covers desktop-chromium / android-pixel / laptop-small; webkit covers
      # mobile-iphone / ipad / the 200pct iPhone pass. --with-deps installs the system
      # libraries the runner image does not ship.
      - name: Install Playwright browsers
        working-directory: frontend
        run: npx playwright install --with-deps chromium webkit

      # Both recipes depend on `build-web`, so `just` builds the SPA first automatically.
      - name: Run the suite
        run: just ${{ matrix.recipe }}

      - name: Upload the Playwright report
        if: ${{ !cancelled() }}
        uses: actions/upload-artifact@v7
        with:
          name: playwright-report-${{ matrix.suite }}
          # e2e-data and drill-data are the scratch SQLite instances the webServer writes;
          # they are megabytes of noise and never useful in a report artifact.
          path: |
            frontend/playwright-report
            frontend/test-results
            !frontend/test-results/e2e-data
            !frontend/test-results/drill-data
          retention-days: 7
          if-no-files-found: ignore
```

---

### Step 3 — Pin Node and make the Playwright run reportable under CI

**Model:** sonnet — two small edits, one of which touches a config with load-time semantics.

**3a.** Create `c:\Users\localuser\dev\evertold\frontend\.nvmrc` containing exactly one line:

```
24
```

(No trailing content. README already states "Node 24+"; this turns that prose into the pin
that both `actions/setup-node` and a local `nvm use` read.)

**3b.** Edit `c:\Users\localuser\dev\evertold\frontend\playwright.config.ts`. It currently has
`reporter: 'list'` at line 75 and no `use.trace`. Under CI, `list` alone leaves nothing to
upload and no way to debug a nightly failure after the fact. Replace the `reporter: 'list',`
line with:

```ts
	// `list` locally, where the terminal *is* the report. Under CI the run is unattended, so
	// add the HTML report and a trace for every failed test — that pair is the whole reason
	// the nightly workflow uploads an artifact. `open: 'never'` keeps the reporter from
	// trying to spawn a browser on a headless runner at the end of the run.
	reporter: process.env.CI ? [['list'], ['html', { open: 'never' }]] : 'list',
```

and add to the existing top-level `use: { … }` block (leave every existing key untouched):

```ts
		// CI only: traces are expensive to record and only ever read after an unattended
		// failure. Locally you have the browser in front of you.
		trace: process.env.CI ? 'retain-on-failure' : 'off',
```

Do **not** change `workers`, `timeout`, `webServer`, `testMatch`, or the project list — every
one of those carries a load-bearing comment explaining a failure it already fixed.

Apply the same `reporter` change to
`c:\Users\localuser\dev\evertold\frontend\playwright.drill.config.ts` (also `reporter: 'list',`
at line 29) for consistency, but no `trace` key there — the drill is not run by any workflow
in this plan.

---

### Step 4 — Write the anti-drift guard `backend/tests/test_ci_workflow.py`

**Model:** opus — the guard's whole value is that it cannot pass vacuously, which is a
classic silent-failure invariant: a regex that matches nothing makes every assertion below
it trivially true and the drift protection disappears without a single red test.

Create `c:\Users\localuser\dev\evertold\backend\tests\test_ci_workflow.py`. Full context for a
cold start:

- The pytest suite runs from `c:\Users\localuser\dev\evertold\backend` (`testpaths = ["tests"]`
  in `backend/pyproject.toml`), so the repo root is
  `Path(__file__).resolve().parents[2]` — this is the exact idiom
  `backend/tests/test_ops_compose.py` already uses; copy it, do not invent a different one.
- **No YAML parser is available.** The backend has no `pyyaml` dependency (`pyproject.toml`
  `[project].dependencies` and `[dependency-groups].dev` — check them; do not add one). Parse
  the workflow files as **text** with `re`.
- Ruff config: line-length 100, double quotes, rules `E,F,W,I,UP,B,SIM`, target py313. Type
  hints are enforced project-wide. Use `from __future__ import annotations` like the
  neighbouring test modules.
- The `justfile` at the repo root declares recipes at column 0. Real forms present in the
  file, all of which the recipe regex must handle:
  `default:`, `setup:`, `dev-api-lan ip:`, `demo *args:`, `ckpt-save name *args:`,
  `drill target="restic":`, `test-e2e: build-web`,
  `check: lint-api test-api lint-web test-web test-e2e test-matrix audit`.
  It also contains two `set` lines that must **not** be mistaken for recipes:
  `set windows-shell := ["sh", "-c"]` and `set positional-arguments := true`.
  Comment lines start with `#`; recipe bodies are indented.

Write these module-level helpers:

```python
REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOW_DIR = REPO_ROOT / ".github" / "workflows"
JUSTFILE = REPO_ROOT / "justfile"

# Recipe declarations sit at column 0: a name, optional parameters, then a colon. `set`
# lines (`set positional-arguments := true`) match the same shape, so they are excluded by
# name rather than by a more fragile pattern.
_RECIPE = re.compile(r"^(?P<name>[a-z][a-z0-9-]*)(?:\s+[^:\n]*)?:", re.MULTILINE)

# `just <recipe>` as it appears in a workflow `run:` line.
_JUST_CALL = re.compile(r"\bjust\s+(?P<name>[a-z][a-z0-9-]*)")

# e2e.yml reaches its recipe through the matrix, so the literal recipe names live on
# `recipe:` lines in the matrix block instead of next to the word `just`.
_MATRIX_RECIPE = re.compile(r"^\s*-?\s*recipe:\s*(?P<name>[a-z][a-z0-9-]*)\s*$", re.MULTILINE)

# The only indirection through `just` that is allowed to be non-literal.
_MATRIX_CALL = "just ${{ matrix.recipe }}"
```

and a `_justfile_recipes() -> set[str]` that applies `_RECIPE` and discards `"set"`, plus a
`_workflow_files() -> list[Path]` returning `sorted(WORKFLOW_DIR.glob("*.yml"))`.

Then these tests, exactly:

| Test | What it asserts |
|---|---|
| `test_workflow_files_exist` | `WORKFLOW_DIR` is a directory and `_workflow_files()` contains both `ci.yml` and `e2e.yml` (compare `{p.name for p in …}`). |
| `test_justfile_recipes_parse` | **The anti-vacuity guard.** `recipes = _justfile_recipes()`; assert `len(recipes) >= 30`, assert `"set" not in recipes`, and assert `{"lint-api", "test-api", "lint-web", "test-web", "build-web", "test-e2e", "test-matrix", "check"} <= recipes`. Docstring must say plainly that every other test in this module is vacuous if this regex stops matching, which is why it asserts a floor rather than just a non-empty set. |
| `test_ci_workflow_runs_the_local_gate` | Every recipe `ci.yml` invokes (`_JUST_CALL` over its text) exists in `_justfile_recipes()`, and the set of invoked recipes is exactly `{"lint-api", "test-api", "lint-web", "test-web", "build-web"}`. |
| `test_e2e_workflow_runs_both_playwright_suites` | `_MATRIX_RECIPE` over `e2e.yml` yields exactly `{"test-e2e", "test-matrix"}`, both present in `_justfile_recipes()`; and every literal `_JUST_CALL` hit in `e2e.yml` is also a real recipe. |
| `test_every_just_invocation_resolves` | For each workflow file, every line containing the word `just` as a command (`re.search(r"\bjust\s", line)`) either matches `_JUST_CALL` with a name in `_justfile_recipes()`, or contains `_MATRIX_CALL` verbatim. Parametrize over `_workflow_files()` with `ids=lambda p: p.name`. Skip lines whose stripped form starts with `#`. |
| `test_workflows_never_invoke_a_check_command_directly` | **The drift guard itself.** For each workflow file, assert none of these substrings appear anywhere in the text: `"uv run pytest"`, `"uv run ruff"`, `"npm run lint"`, `"npm run check"`, `"npm run build"`, `"npm run test"`, `"npm test"`, `"npx playwright test"`. Failure message must name the offending file and substring and say: use the `just` recipe instead. (`npm ci`, `uv sync --locked` and `npx playwright install` are setup, not checks, and are deliberately absent from the list.) |
| `test_node_pin_is_a_single_major` | `frontend/.nvmrc` exists, its stripped content is all digits, `int(...) >= 24`, and every workflow that contains `setup-node` also contains `node-version-file: frontend/.nvmrc` (so a hardcoded `node-version:` can never reappear alongside the pin file). |

Module docstring should follow the house style set by `test_ops_compose.py`: explain that no
application code is under test here, that the invariant being protected is *CI and
`just check` run the same commands*, and that the guard is text-based because the backend
carries no YAML parser.

---

### Step 5 — Document CI in `README.md`

**Model:** haiku — mechanical documentation edit, fully specified, batches with Step 6.

Two edits to `c:\Users\localuser\dev\evertold\README.md`:

**5a.** Immediately under the `# Evertold` heading (line 1) and above the
`> Working title — …` blockquote, add the status badges:

```markdown
[![CI](https://github.com/TheGeneCode/EverTold/actions/workflows/ci.yml/badge.svg)](https://github.com/TheGeneCode/EverTold/actions/workflows/ci.yml)
[![E2E](https://github.com/TheGeneCode/EverTold/actions/workflows/e2e.yml/badge.svg)](https://github.com/TheGeneCode/EverTold/actions/workflows/e2e.yml)
```

**5b.** Insert a new `### Continuous integration` subsection **after** the `### Task recipes`
section (which ends at the "`just check` is the pre-commit gate…" paragraph, ~line 99) and
**before** `### Demo environment` (~line 100):

```markdown
### Continuous integration

Two workflows, both in [`.github/workflows/`](.github/workflows/):

| Workflow | Trigger | What it runs |
|---|---|---|
| `ci.yml` | Push to `main`, every pull request, manual dispatch | Backend job: `just lint-api`, `just test-api`. Frontend job: `just lint-web`, `just test-web`, `just build-web`. The two jobs run in parallel. |
| `e2e.yml` | Nightly at 07:17 UTC, manual dispatch | `just test-e2e` and `just test-matrix`, one runner each. Uploads the Playwright HTML report and failure traces as artifacts (7-day retention). |

Every step invokes a **`just` recipe**, never the underlying command — so CI and
`just check` cannot drift apart. `backend/tests/test_ci_workflow.py` enforces exactly that:
it fails if a workflow ever calls `uv run pytest`, `npm run lint`, `npx playwright test` (and
friends) directly, or names a recipe the `justfile` does not define.

The Playwright suites are deliberately out of the push gate — they run for tens of minutes,
and a gate that slow gets switched off. Node is pinned once in
[`frontend/.nvmrc`](frontend/.nvmrc), which both `actions/setup-node` and a local `nvm use`
read.
```

Also update the Prerequisites line in `### Development` (~line 49) so the Node pin is
discoverable: change `Node 24+` to
``Node 24+ (pinned in [`frontend/.nvmrc`](frontend/.nvmrc))``.

Leave `just check`'s own description alone — it remains the local pre-commit gate, and it is
still broader than `ci.yml` (it also runs the e2e suites and `just audit`).

---

### Step 6 — Mark the improvement item done

**Model:** haiku — mechanical doc edit following an in-file convention, batches with Step 5.

Edit `c:\Users\localuser\dev\evertold\docs\ENGINEERING-IMPROVEMENTS.md`. Change the heading at
line 65 from:

```markdown
## 2. CI pipeline (GitHub Actions)
```

to:

```markdown
## 2. CI pipeline (GitHub Actions) — DONE (2026-08-25)
```

and replace the `**Prompt:**` blockquote and the `**Why:**` paragraph with a short
what-actually-landed note, matching the shape item 1 uses:

```markdown
`.github/workflows/ci.yml` (push to `main` + every PR + dispatch) runs the backend job
(`just lint-api`, `just test-api`) and the frontend job (`just lint-web`, `just test-web`,
`just build-web`) in parallel; `.github/workflows/e2e.yml` runs `just test-e2e` and
`just test-matrix` nightly at 07:17 UTC and on dispatch, uploading the Playwright report as
an artifact. See `plans/21 - github-actions-ci/` for the plan.

Every step invokes a `just` recipe rather than the raw command, which is what makes "CI and
local runs cannot drift" structural rather than aspirational — and
`backend/tests/test_ci_workflow.py` fails the build if a workflow ever calls a check command
directly or names a recipe the `justfile` does not define. Two deliberate consequences: CI
inherits `test-api`'s `-x`, so it reports the first failure rather than all of them (change
it in the `justfile` if that ever bites, so both sides move together); and `just audit` and
`just drill-onboarding` stayed out of both workflows — the first is network- and
advisory-DB-dependent, the second rebuilds a database from scratch.
```

Do not renumber the other items.

---

## Tests

All in `c:\Users\localuser\dev\evertold\backend\tests\test_ci_workflow.py` (Step 4). No fixtures
needed from `backend/tests/conftest.py` — these tests read files, they never build an app.

| Test | Setup | Expected result |
|---|---|---|
| `test_workflow_files_exist` | Read `.github/workflows/*.yml` | `{"ci.yml", "e2e.yml"}` is a subset of the filenames found |
| `test_justfile_recipes_parse` | Apply the recipe regex to the repo-root `justfile` | ≥30 recipes found; `"set"` absent; the 8 gate recipes all present — the anti-vacuity floor for every test below |
| `test_ci_workflow_runs_the_local_gate` | Scan `ci.yml` for `just <name>` | Exactly `{lint-api, test-api, lint-web, test-web, build-web}`, all real recipes |
| `test_e2e_workflow_runs_both_playwright_suites` | Scan `e2e.yml`'s matrix for `recipe: <name>` | Exactly `{test-e2e, test-matrix}`, both real recipes |
| `test_every_just_invocation_resolves` (parametrized per workflow) | Every non-comment line containing `just ` | Each is either a literal, existing recipe or the verbatim `just ${{ matrix.recipe }}` |
| `test_workflows_never_invoke_a_check_command_directly` (parametrized per workflow) | Search each workflow's text for `uv run pytest`, `uv run ruff`, `npm run lint`, `npm run check`, `npm run build`, `npm run test`, `npm test`, `npx playwright test` | None present; failure message names the file, the substring, and points at the recipe |
| `test_node_pin_is_a_single_major` | Read `frontend/.nvmrc` and each workflow | Content is digits, `>= 24`; every workflow using `setup-node` references `node-version-file: frontend/.nvmrc` |

**Negative-control check to run once by hand during implementation** (do not commit): add
`run: uv run pytest` to a scratch copy of `ci.yml` and confirm
`test_workflows_never_invoke_a_check_command_directly` goes red. A drift guard that has never
been seen to fail is not a guard.

## Verification

```sh
# Backend — the new test plus the whole suite (the gate CI itself will run)
cd backend && uv run pytest tests/test_ci_workflow.py -x -q
cd backend && uv run ruff check src tests alembic && uv run ruff format --check src tests alembic
just test-api

# Frontend — playwright.config.ts is TypeScript the typechecker covers
just lint-web

# Workflow syntax, before pushing (actionlint is a one-shot download, not a repo dependency)
docker run --rm -v "$PWD":/repo --workdir /repo rhysd/actionlint:latest -color
```

Then, after the branch is pushed:

1. Confirm **CI** appears in the Actions tab and both jobs go green.
2. Trigger **E2E** manually via `workflow_dispatch` (Actions → E2E → Run workflow) and
   confirm both matrix legs pass and each uploads a `playwright-report-*` artifact — the
   nightly cron must not be the first time these run.
3. Confirm the two README badges resolve (they 404 until the workflows have run once).
