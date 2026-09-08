# Plan: pytest markers so the backend suite can be sliced (`docs/TEST-PERFORMANCE.md` §T4)

## Context

`backend/tests/` has no custom pytest markers and `[tool.pytest.ini_options]` registers
none, so every backend run is all-or-nothing and plans hand-pick individual test files in
their `## Verification` blocks to work around it. One group is disproportionately
expensive and disproportionately irrelevant to feature work: the tests that shell out to
`bash`, `powershell` and `docker compose` to verify `scripts/`, `ops/`, `docker-compose*.yml` and
the deploy toolkit. They are also the known MSYS/xdist flake source recorded in the
`qa-boundary-tester` memory `qa-boundary-tester-msys-bash-xdist-timeout`. This plan
registers an `ops` marker (plus a diagnostic `slow` label), applies it, and wires it into
the T2 verification tiers so `check-fast` stops paying for — and stops flaking on — checks
that Python and Svelte changes cannot break. `check-full` and `.github/workflows/ci.yml`
keep running everything, unconditionally.

## Measured data (this plan's evidence)

All figures measured **2026-09-08** on the 16-core Windows dev box at `4425f83`, Git Bash,
`-n auto` = 16 xdist workers. `uv run pytest --durations=50` was run serially first, as the
prompt requires; the grouping below follows those numbers, not intuition.

| Run | Command | Result |
|---|---|---|
| Whole suite, serial | `uv run pytest --durations=50 -q` | **604.82s (10m04s)**, 3447 passed, 1 skipped |
| The four `ops` modules, serial | `uv run pytest -q <4 files>` | **122.21s**, 144 passed |
| `test_schemas_package.py`, serial | `uv run pytest -q tests/test_schemas_package.py` | **15.96s**, 14 passed |
| Whole suite, `-n auto` (today's `test-api`) | `uv run pytest -x -q -n auto` | **FLAKED — 2 failed, 2694 passed in 115.41s** (see below) |
| Suite minus the four `ops` modules, `-n auto` | same, `--ignore` ×4 | **97.06s**, 3303 passed, 1 skipped, green |

**§T4's numbers were pre-T1 and reconcile exactly.** §T4 quotes "158 tests in 138.8s ... of
the 18m08s serial runtime". The serial suite is now **604.82s**, not 18m08s (T1 landed in
between). The group itself is unchanged — 144 + 14 = 158 tests, 122.21 + 15.96 = 138.17s —
because these tests never touched the Alembic-replay fixture T1 fixed. So the group's
*share* of serial runtime has roughly doubled: **4.2% of the tests for 20.2% of the serial
runtime**, at 0.85s/test against a **0.175s** suite average (§T4's 0.32s average was
pre-T1). It is now the single largest concentration of cost in the suite.

**38 of the 50 slowest tests are in the four `ops` modules**, totalling ~74.9s of that
top-50 list: `test_nas_checkpoint_script.py` 15 tests / ~27.0s, `test_ops_deploy_scripts.py`
15 / ~22.0s, `test_nas_scripts_functional.py` 7 / ~16.0s, `test_ops_compose.py` 1 / 9.93s
(its single slowest `bash -n` sweep). The largest non-`ops` contributor to the tail is
`test_import_reader.py` at ~15.1s across 6 archive-cap boundary tests.

**The flake is not hypothetical — the baseline run reproduced it live, today.** The
unfiltered `-n auto` run failed on
`test_ops_compose.py::test_backup_scripts_are_syntactically_valid` and
`test_ops_compose.py::test_nas_update_script_and_smoke_script_are_syntactically_valid`, both
`subprocess.TimeoutExpired` on `bash -n` **at the already-raised `timeout=30`**, on workers
gw2 and gw5 — precisely the failure the `qa-boundary-tester-msys-bash-xdist-timeout` memory
describes, and precisely the two tests whose own inline comments explain the earlier 10s →
30s bump. `-x` then aborted the run at 2694 tests. **`just check-fast` is not merely slow on
this box today; it is intermittently red for a reason that has nothing to do with the code
under change.** The `-m "not ops"` equivalent ran green.

**Timing claim, stated honestly.** Because the baseline flaked, the clean parallel figure to
compare against is the documented **118.59s** (`docs/TEST-PERFORMANCE.md` baseline table,
2026-09-05, same box, 3446 tests). Against that, `test-api-fast` at **97.06s** saves
**~21.5s (−18%)** on the backend leg, taking `check-fast` from ~3m49s to roughly **~3m27s**.
That is a real but modest saving — *not* the 20.2% the serial share suggests, because the
tier runs `-n auto` and xdist already absorbs much of the subprocess cost. Do not quote the
serial share as if it were the tier saving. The two wins that actually justify this change
are **removing a reproducible flake from the per-change gate** and **making the suite
sliceable** so a `scripts/`-touching plan can name its own verification.

**`slow` label — the measured list.** The `--durations=50` tail bottoms out at 1.17s, so a
threshold of **≥ 2.0s serial, non-`ops`** yields a provably complete list of **9 tests,
~31.4s**:

| Serial | Test |
|---|---|
| 6.67s | `test_schemas_package.py::test_domain_modules_import_standalone_in_a_fresh_interpreter` |
| 4.74s | `test_dev_seed_api.py::test_bulk_entries_route_accepts_count_at_the_maximum_boundary` |
| 4.46s | `test_export_visibility.py::test_some_archive_in_some_world_is_non_empty` |
| 3.52s | `test_import_reader.py::test_nothing_is_written_on_any_rejection[zip_bomb]` |
| 3.36s | `test_import_reader.py::test_rejects_a_zip_bomb` |
| 2.30s | `test_import_reader.py::test_total_declared_exactly_at_cap_is_accepted` |
| 2.17s | `test_import_reader.py::test_reader_rejects_total_media_bytes_one_over_the_whole_archive_cap` |
| 2.07s | `test_import_reader.py::test_reader_accepts_total_media_bytes_exactly_at_the_whole_archive_cap` |
| 2.06s | `test_search_visibility.py::test_search_finds_something_in_every_world` |

Every one of them tests **Python**, and five are archive/zip-bomb boundary cases — exactly
the tests a gate must not skip. Their combined 31.4s is 5.2% of the serial suite and far
less under `-n auto`. That is why `slow` is a label and nothing deselects it.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| pytest config (markers go here) | `C:\Users\localuser\dev\evertold\backend\pyproject.toml`, `[tool.pytest.ini_options]` |
| Verification tiers (T2) | `C:\Users\localuser\dev\evertold\justfile` — `test-api:44`, `check-fast:342`, `check-full:370` |
| Linux CI reproducer that must stay unfiltered | `C:\Users\localuser\dev\evertold\justfile` — `ci-api:75` |
| Justfile/workflow anti-drift guard + its parsing helpers | `C:\Users\localuser\dev\evertold\backend\tests\test_ci_workflow.py` (`_RECIPE`, `_RECIPE_LINE`, `_recipe_deps()`, `_transitive_deps()`, `_invoked_recipes()`) |
| Recipe-body regex to mirror for a new `_recipe_body()` helper | `test_ci_workflow.py::test_check_e2e_smoke_forwards_extra_args_after_both_pinned_projects` (the `^check-e2e-smoke \+specs: build-web\n(?P<body>(?:^[ \t].*\n?)+)` pattern) |
| Push gate that must not weaken | `C:\Users\localuser\dev\evertold\.github\workflows\ci.yml` |
| Tier documentation to keep true | `C:\Users\localuser\dev\evertold\README.md` (recipe table ~L106-109, tier prose ~L111-125, CI table ~L132) and `C:\Users\localuser\dev\evertold\CLAUDE.md` § Workflow |
| Issue this closes | `C:\Users\localuser\dev\evertold\docs\TEST-PERFORMANCE.md` §T4 (L418-470), baseline table (L32-45), §Sequencing (L595) |

## Approach

Two markers with two different jobs, and only one of them is ever deselected.

**`ops` is a *scope* marker**, not a cost marker: it means "this test's subject is an ops
artefact — a shell/PowerShell script, a compose file, deploy config — not importable
Python." It goes on four whole modules as a module-level `pytestmark`:
`test_nas_scripts_functional.py`, `test_ops_compose.py`, `test_ops_deploy_scripts.py`,
`test_nas_checkpoint_script.py`. A new `test-api-fast` recipe runs `-m "not ops"` and
becomes `check-fast`'s backend leg; `test-api` keeps its exact current definition, so
`check-full`, `ci-api` and `ci.yml` are unchanged and still run every test. A second new
recipe, `test-api-ops`, runs `-m ops` **serially** (no `-n auto`) — that is the exact
configuration the MSYS flake memory says is reliable, and at the measured cost it is well
inside the 600s ceiling.

Deselecting by *scope* rather than by *cost* is what makes the loss bounded and nameable:
the fast tier stops covering ops artefacts, and CLAUDE.md § Workflow makes it a standing
rule that a plan touching `scripts/`, `ops/`, `docker-compose*.yml` or deploy config names
`just test-api-ops` in its `## Verification` block. CI runs the full set on every push, so
worst-case exposure is one push cycle.

**Deliberate deviation from the §T4 file list:** `tests/test_schemas_package.py` is *not*
marked `ops` even though §T4 groups it there by cost profile. Its subject is Python —
`__all__` resolution, import cycles, the modularization limit, OpenAPI component stability
— and it holds a DB-backed `client` fixture test. Dropping it from the per-change gate
would silently stop guarding schema work, which is exactly the kind of coverage rot a
cost-based deselection causes. Its one genuinely expensive test (a fresh-interpreter
import sweep) gets the `slow` label instead.

**`slow` is a label, not a filter.** It is registered and applied to the measured
outliers, and **no tier deselects it**. It exists so `uv run pytest -m slow --durations=0`
re-audits the tail in one command, and so a future inner-loop recipe has something to
filter on. Building a gate that skips tests because they are slow is how a gate rots; this
plan refuses to do that while still making the tail visible.

`--strict-markers` and `--strict-config` go into `addopts` so a typo'd `@pytest.mark.opz`
fails loudly instead of registering a new marker that nothing selects. Rejected: a
`conftest.py` `pytest_collection_modifyitems` hook that auto-marks by filename (invisible,
and it makes the marker a function of a naming convention rather than a decision), and
per-test `@pytest.mark.ops` decorators on all 144 tests (churn, and a new test added to an
ops module would silently miss the marker).

## Implementation Steps

**Model profile:** 0 opus · 7 sonnet · 1 haiku

### Step 1 — Register the markers in `backend/pyproject.toml`

**Model:** sonnet — small, but it changes how every pytest invocation in the repo behaves.

File: `C:\Users\localuser\dev\evertold\backend\pyproject.toml`.

Replace the `[tool.pytest.ini_options]` block's opening lines so that the existing
`testpaths` and `filterwarnings` entries are preserved verbatim and two new keys are added
**above** `filterwarnings`:

```toml
[tool.pytest.ini_options]
testpaths = ["tests"]

# `--strict-markers` turns a typo'd `@pytest.mark.opz` into a collection error instead of a
# silently-registered marker that no `-m` expression will ever select — which would put a
# test in neither the fast tier nor the ops tier. `--strict-config` does the same for an
# unknown key in this table.
addopts = ["--strict-markers", "--strict-config"]

markers = [
    # A *scope* marker, not a cost marker: the subject under test is an ops artefact — a
    # bash/PowerShell script under `scripts/` or `ops/`, a `docker-compose*.yml`, or deploy config —
    # reached by shelling out to `bash`, `powershell` or `docker compose`, not by importing
    # Python. Python and Svelte feature work cannot break these, so `just test-api-fast`
    # (and therefore `just check-fast`) deselects them; `just test-api`, `just check-full`
    # and `.github/workflows/ci.yml` still run every one of them, unconditionally.
    # Run the set on its own with `just test-api-ops` — which a plan touching `scripts/`,
    # `docker-compose*.yml` or deploy config must name in its `## Verification` block
    # (CLAUDE.md § Workflow). Rationale and measurements: docs/TEST-PERFORMANCE.md §T4.
    "ops: verifies an ops artefact (scripts/, ops/, docker-compose*.yml, deploy config) by shelling out",
    # A cost *label*, deliberately not a filter: NO verification tier deselects `slow`.
    # Deselecting tests because they are expensive is how a gate quietly stops covering
    # things; deselecting by scope (`ops`) keeps the loss bounded and nameable. This label
    # exists so the tail can be re-audited in one command --
    # `cd backend && uv run pytest -m slow --durations=0` -- and so a future inner-loop
    # recipe has something to filter on.
    "slow: measured outlier in the serial --durations tail; labelled, never deselected",
]
filterwarnings = [
    ... existing block unchanged, comment and all ...
]
```

Do not touch `[tool.ruff]`, `[tool.ruff.lint]` or `[tool.ruff.format]`.

### Step 2 — Apply the `ops` marker to the four ops modules

**Model:** sonnet — mechanical, but two files already have a `pytestmark` that must become
a list rather than be overwritten.

All paths under `C:\Users\localuser\dev\evertold\backend\tests\`.

1. **`test_ops_compose.py`** — line 27 currently reads
   `pytestmark = pytest.mark.skipif(shutil.which("docker") is None, reason=...)`. Replace
   with:

   ```python
   pytestmark = [
       pytest.mark.ops,
       pytest.mark.skipif(
           shutil.which("docker") is None,
           reason="docker CLI not available in this environment",
       ),
   ]
   ```

2. **`test_nas_checkpoint_script.py`** — line 38 currently reads
   `pytestmark = pytest.mark.skipif(not _HAS_POWERSHELL, reason=...)`. Replace with:

   ```python
   pytestmark = [
       pytest.mark.ops,
       pytest.mark.skipif(
           not _HAS_POWERSHELL, reason="powershell not available in this environment"
       ),
   ]
   ```

3. **`test_ops_deploy_scripts.py`** — has no module-level `pytestmark` (the
   `pytestmark_nas_deploy` name at line 330 is a decorator alias, not a collected marker,
   and must be left exactly as it is). Add, immediately after the
   `REPO_ROOT = Path(__file__).resolve().parents[2]` line near the top of the module:

   ```python
   # Every test in this module drives a PowerShell script through a subprocess; the subject
   # is `scripts/*.ps1`, not importable Python. See pyproject.toml's `ops` marker.
   pytestmark = pytest.mark.ops
   ```

4. **`test_nas_scripts_functional.py`** — has no module-level `pytestmark`. Add the same
   two-line comment + `pytestmark = pytest.mark.ops` immediately after the module's import
   block (after `import pytest`, before the first constant or fixture).

Do **not** add `ops` to `test_schemas_package.py`, `test_ops_manifest.py`,
`test_ops_migrate.py`, `test_ops_attachment_backup.py`, `test_ci_workflow.py` or
`test_checkpoint_cli.py` — see the Approach section and Step 3.

### Step 3 — Apply the `slow` label to the nine measured outliers

**Model:** sonnet — the list is fixed by the measurement table, but the parametrize
interaction needs care.

Add `@pytest.mark.slow` to exactly the nine test functions in the **`slow` label** table of
the Measured data section — no others, and do not re-measure or re-derive the list. All
paths under `C:\Users\localuser\dev\evertold\backend\tests\`:

| File | Test function |
|---|---|
| `test_schemas_package.py` | `test_domain_modules_import_standalone_in_a_fresh_interpreter` |
| `test_dev_seed_api.py` | `test_bulk_entries_route_accepts_count_at_the_maximum_boundary` |
| `test_export_visibility.py` | `test_some_archive_in_some_world_is_non_empty` |
| `test_import_reader.py` | `test_nothing_is_written_on_any_rejection` |
| `test_import_reader.py` | `test_rejects_a_zip_bomb` |
| `test_import_reader.py` | `test_total_declared_exactly_at_cap_is_accepted` |
| `test_import_reader.py` | `test_reader_rejects_total_media_bytes_one_over_the_whole_archive_cap` |
| `test_import_reader.py` | `test_reader_accepts_total_media_bytes_exactly_at_the_whole_archive_cap` |
| `test_search_visibility.py` | `test_search_finds_something_in_every_world` |

Placement: `@pytest.mark.slow` goes **above** any existing `@pytest.mark.parametrize` /
`@pytest.mark.skipif` on the same function, and each gets a one-line comment naming its
measured serial cost and the date, e.g.

```python
# ~6.67s serial (2026-09-08): one fresh interpreter spawned per domain module.
@pytest.mark.slow
def test_domain_modules_import_standalone_in_a_fresh_interpreter() -> None:
```

One caveat to record in the comment on `test_nothing_is_written_on_any_rejection`: only its
`[zip_bomb]` parameter measured 3.52s, but a function-level mark labels every parameter.
That is acceptable precisely because `slow` is a label nothing filters on — note it rather
than reaching for `pytest.param(..., marks=...)`.

No test gains or loses coverage in this step, and no recipe's behaviour changes.

### Step 4 — Add the `test-api-fast` and `test-api-ops` recipes and repoint `check-fast`

**Model:** sonnet — four edits to `C:\Users\localuser\dev\evertold\justfile`; the two that
matter (the new recipes' flags, and `check-fast`'s backend leg) each have a Step 5 guard
test that fails if they are wrong.

1. Leave the existing recipe at line 44 **exactly** as it is:

   ```
   # Backend tests
   test-api:
       cd backend && uv run pytest -x -q -n auto
   ```

   Everything downstream of the unfiltered run — `check-full`, `ci-api`, `ci.yml` —
   depends on it staying unfiltered.

2. Immediately after it, add:

   ```
   # The backend suite minus the `ops` marker: everything Python or Svelte feature work can
   # actually break. This is `check-fast`'s backend leg, and the only recipe in the repo that
   # filters the suite — `test-api`, `ci-api` and `.github/workflows/ci.yml` all still run
   # every test, so nothing is ever skipped for more than one push cycle. The deselected set
   # is scripts/, ops/, docker-compose*.yml and the deploy toolkit; run it with `test-api-ops`.
   # See docs/TEST-PERFORMANCE.md §T4.
   test-api-fast:
       cd backend && uv run pytest -x -q -n auto -m "not ops"

   # Only the `ops` set: the tests that shell out to bash/powershell/docker compose to check
   # `scripts/`, `ops/`, `docker-compose*.yml` and the deploy scripts. A plan touching any of those
   # names this recipe in its `## Verification` block (CLAUDE.md § Workflow).
   #
   # Serial on purpose — no `-n auto`. These are the exact tests the qa-boundary-tester memory
   # `qa-boundary-tester-msys-bash-xdist-timeout` records as flaking under `-n auto` on this
   # box: Git Bash/MSYS fork-exec contention across 16 workers pushes a normally-sub-second
   # `bash -n` past its subprocess timeout, and the same test passes every time in isolation.
   # The set is small enough that serial is affordable, so it is also flake-free.
   test-api-ops:
       cd backend && uv run pytest -x -q -m ops
   ```

3. At line 342, change the backend leg of `check-fast`:

   ```
   check-fast: lint-api test-api-fast lint-web test-web
   ```

   and extend the comment block directly above it with a sentence: the backend leg is
   `test-api-fast`, not `test-api`, because it deselects `ops` (§T4) — `check-full` and CI
   still run the full suite.

4. In the tier header comment block (around line 330), add the measured figures: the
   backend leg is now `test-api-fast` at ~97s (3303 tests) rather than `test-api` at
   ~118.6s (3447), so `check-fast` is ~3m27s rather than ~3m49s — and note that the larger
   win is that `test-api-fast` cannot hit the MSYS/xdist `bash -n` timeout that reproduced
   in the unfiltered run on 2026-09-08. Correct the stale `test-api 3m24s` figure in that
   block while you are there; it predates T1 (the measured value is 118.59s).

`check-full` at line 370 and `ci-api` at line 75 are **not** edited.

### Step 5 — Extend the justfile guard in `test_ci_workflow.py`

**Model:** sonnet — must not weaken the existing anti-drift assertions while adding new
ones.

File: `C:\Users\localuser\dev\evertold\backend\tests\test_ci_workflow.py` (588 lines).

1. In `test_check_fast_stays_inside_the_600s_ceiling` (~L450), change the equality to:

   ```python
   assert deps["check-fast"] == ["lint-api", "test-api-fast", "lint-web", "test-web"]
   ```

   and extend its docstring to say the backend leg is deliberately the `ops`-deselecting
   variant. Leave the `_OVER_CEILING` intersection assertion untouched.

2. In `test_justfile_recipes_parse` (~L162), add `"test-api-fast"` and `"test-api-ops"` to
   the required-recipes set.

3. Add a module-level helper next to `_recipe_deps()`, mirroring the body regex already
   used by `test_check_e2e_smoke_forwards_extra_args_after_both_pinned_projects`:

   ```python
   def _recipe_body(name: str) -> str:
       """The indented body lines of one justfile recipe, verbatim."""
       text = JUSTFILE.read_text(encoding="utf-8")
       match = re.search(
           rf"^{re.escape(name)}(?:\s+[^:\n]*)?:[^\n]*\n(?P<body>(?:^[ \t].*\n?)+)",
           text,
           re.MULTILINE,
       )
       assert match is not None, f"recipe body for `{name}` not found in {JUSTFILE}"
       return match["body"]
   ```

4. Add these tests in a new `# --- Marker-slicing guards ---` section at the end of the
   file:

   | Test | Assertion |
   |---|---|
   | `test_recipe_body_helper_reads_a_known_body` | anti-vacuity: `_recipe_body("test-api")` contains `uv run pytest` and does not contain the `test-api-fast` body's `-m "not ops"` — proving the regex anchors on the exact name and stops at the next declaration |
   | `test_test_api_runs_the_whole_backend_suite_unfiltered` | `" -m "` not in `_recipe_body("test-api")` — the recipe `check-full`, `ci-api` and `ci.yml` all reach must never grow a marker filter |
   | `test_test_api_fast_deselects_exactly_ops` | `_recipe_body("test-api-fast")` contains `-m "not ops"` and contains `-n auto` |
   | `test_test_api_ops_selects_ops_and_runs_serially` | `_recipe_body("test-api-ops")` contains `-m ops` and does **not** contain `-n ` — pins the serial choice against the MSYS/xdist flake |
   | `test_ci_runs_the_unfiltered_backend_suite` | `"test-api-fast" not in _invoked_recipes(ci.yml text)` and `"test-api" in` it — the push gate must stay unconditional |
   | `test_ci_api_reproducer_stays_unfiltered` | `_recipe_body("ci-api")` contains `just lint-api test-api"` and not `test-api-fast` — the Linux reproducer must reproduce the full CI run |

   Each test carries a docstring naming what regression it catches, in the style of the
   existing module.

### Step 6 — New marker-drift guard `backend/tests/test_pytest_markers.py`

**Model:** sonnet — the classification rule is the load-bearing part.

New file `C:\Users\localuser\dev\evertold\backend\tests\test_pytest_markers.py`. Text/AST-based
only, no subprocess (`tomllib` and `ast` are stdlib; the backend carries no YAML/TOML
dependency and must not gain one). Module docstring: this guards the *classification*, not
any application code — a new subprocess-heavy test module that nobody marks would land in
`check-fast` and reintroduce both the cost and the MSYS flake §T4 removed.

Constants:

```python
BACKEND_ROOT = Path(__file__).resolve().parents[1]
TESTS_DIR = BACKEND_ROOT / "tests"
PYPROJECT = BACKEND_ROOT / "pyproject.toml"

_OPS_MODULES = frozenset({
    "test_nas_scripts_functional.py",
    "test_ops_compose.py",
    "test_ops_deploy_scripts.py",
    "test_nas_checkpoint_script.py",
})

# Modules that shell out but are deliberately NOT `ops`, each with the reason. Adding a
# module here is a decision, which is the point: the guard forces one.
_NOT_OPS_BY_DESIGN = {
    "test_schemas_package.py": "subject is Python (__all__, import cycles, OpenAPI), not an ops artefact",
    "test_checkpoint_cli.py": "subject is evertold.checkpoint, a Python CLI module",
}
_SUBPROCESS_THRESHOLD = 1
```

Tests:

| Test | Assertion |
|---|---|
| `test_markers_are_registered` | `tomllib.load(PYPROJECT.open("rb"))`'s `tool.pytest.ini_options.markers` has an entry whose name (text before the first `:`) is `ops`, and one that is `slow` |
| `test_marker_strictness_is_on` | `"--strict-markers"` and `"--strict-config"` are both in `...ini_options.addopts` |
| `test_every_ops_module_carries_the_marker` | for each name in `_OPS_MODULES`: parse with `ast`, find the module-level `pytestmark` assignment, and assert `pytest.mark.ops` appears in it (bare `Attribute` or inside a `List`) |
| `test_no_module_outside_the_ops_set_claims_the_marker` | the inverse sweep: no other `tests/*.py` mentions `pytest.mark.ops` — keeps `_OPS_MODULES` the single list. **Must exclude this guard module itself** (`Path(__file__).name`), which necessarily contains the literal string; a sweep that forgets that fails on its own source |
| `test_every_subprocess_module_is_classified` | every `tests/test_*.py` whose source contains ≥ `_SUBPROCESS_THRESHOLD` occurrences of `"subprocess."` is in `_OPS_MODULES` or `_NOT_OPS_BY_DESIGN`, with a failure message telling the author to mark it `ops` or record why not |
| `test_exemption_reasons_are_non_empty_and_modules_exist` | anti-vacuity: every key of `_NOT_OPS_BY_DESIGN` is a real file and every value is a non-empty string |
| `test_ops_module_list_is_not_vacuous` | every name in `_OPS_MODULES` exists on disk and the four together declare ≥ 100 `def test_` functions — a renamed-away module cannot make the guard silently empty |
| `test_slow_label_is_applied_somewhere` | at least one `tests/*.py` **other than this guard module** contains `@pytest.mark.slow`, so the registered marker is not decorative — apply the same `Path(__file__).name` exclusion as the sweep above |

### Step 7 — Documentation

**Model:** haiku — fully specified prose edits across four files, verifier-caught by the
Step 5 and Step 6 guards and by `just lint-api`.

1. **`C:\Users\localuser\dev\evertold\CLAUDE.md` § Workflow.** After the existing
   "Verification tiers" bullet, insert:

   ```
   - **Backend markers** (`backend/pyproject.toml`): `ops` marks the tests whose subject is an
     ops artefact — `scripts/`, `ops/`, `docker-compose*.yml`, deploy config — reached by shelling out.
     `just test-api-fast` (and therefore `just check-fast`) deselects them; `just test-api`,
     `just check-full` and `.github/workflows/ci.yml` always run everything. **A plan that
     touches `scripts/`, `ops/`, `docker-compose*.yml` or deploy config must name `just test-api-ops`
     in its `## Verification` block** — the fast tier will not catch a break there. `slow` is a
     cost label only; no tier deselects it.
   ```

   and extend the existing "A plan's `## Verification` block should name these tiers…"
   bullet with: `…and must add `just test-api-ops` when the change touches ops artefacts.`

2. **`C:\Users\localuser\dev\evertold\README.md`.** In the recipe table (~L106) add two rows
   above the `just check-fast` row:

   | `just test-api-fast` | Backend tests minus the `ops` marker — `check-fast`'s backend leg |
   | `just test-api-ops` | Only the `ops` tests (scripts, compose, deploy), run serially |

   Update the `just check-fast` row to say `lint-api` + **`test-api-fast`** + `lint-web` +
   `test-web`. In the tier prose (~L113-115), replace the clause "and it is the same set
   `ci.yml` enforces on every push" — it is no longer true — with: "CI enforces a
   *superset*: `ci.yml` runs the unfiltered `just test-api`, so the `ops` tests
   `check-fast` skips still gate every push." In the CI table (~L132), replace "Together
   those four checks are exactly `just check-fast`" with "Together those four checks are
   `just check-fast` plus the `ops` tests it deselects — CI runs the backend suite
   unfiltered."

3. **`C:\Users\localuser\dev\evertold\docs\TEST-PERFORMANCE.md`.** Add a Resolved banner at the
   top of §T4 (L420) in the exact shape of §T2's (L151-157): dated, naming the markers, the
   three recipes, the deliberate exclusion of `test_schemas_package.py` and why, the
   before/after numbers from the Measured data section, and the two guard modules. Add
   `test-api-fast` and `test-api-ops` rows to the baseline table (L32-45) with the measured
   figures and the date. Update §Sequencing's "T4 is a small follow-on to T2" sentence to
   past tense.

4. Retitle §T4's heading to `### T4. ~~The backend suite has no markers, so it cannot be
   sliced~~ — RESOLVED 2026-09-08`, matching the §T1/§T3 convention.

### Step 8 — Measure, and record the real numbers

**Model:** sonnet — judgment about what the numbers mean, and honesty about what was and
was not measured.

The **before** numbers are already measured and are in the Measured data section — do not
re-derive them. Run these three once each from `C:\Users\localuser\dev\evertold`, recording
wall-clock and test counts, to confirm the marker selection matches the `--ignore`-based
simulation the Measured data section used:

```
just test-api-fast     # expect ~97s, 3303 passed + 1 skipped, green
just test-api-ops      # expect ~122s serial, 144 passed, green
just check-fast        # expect ~3m25-3m30s end to end
```

Then fill in the after-figures in the justfile tier comment (Step 4.4), the README rows and
the §T4 banner (Step 7). Two honesty rules for what you write there:

- **The counts must partition.** `test-api-fast` (3303 + 1 skipped) + `test-api-ops` (144) =
  3448 = the unfiltered collection. If they do not add up, a test fell between the two
  slices — that is a bug in the marker application, not a rounding difference. Fix it before
  writing any number down.
- **Do not quote the serial share as the tier saving.** The measured backend-leg saving is
  ~21.5s (−18%) against the documented clean 118.59s baseline, not the 20.2% share of serial
  runtime the `ops` group represents. Say so in the §T4 banner. The flake removal is the
  larger win and stands on its own; do not inflate the timing claim to justify the change.

Do **not** run an unfiltered `just test-api` here expecting a clean before-number. It flaked
on this box during this plan's own measurement (two `bash -n` timeouts under `-n auto`), so
a red run there is evidence for this change, not against it — if it happens, record it and
move on rather than re-running until it goes green.

## Tests

Fixtures: none needed — both guard modules are text/AST-only and use no `conftest.py`
fixture (deliberately: `test_ci_workflow.py` sets that precedent, and a DB fixture here
would be exactly the §T6 anti-pattern).

| Test | Setup | Expected |
|---|---|---|
| `test_pytest_markers.py::test_markers_are_registered` | parse `backend/pyproject.toml` with `tomllib` | `ops` and `slow` both present in `tool.pytest.ini_options.markers` |
| `test_pytest_markers.py::test_marker_strictness_is_on` | same | `--strict-markers` and `--strict-config` both in `addopts` |
| `test_pytest_markers.py::test_every_ops_module_carries_the_marker` | `ast.parse` each of the four ops modules | each has a module-level `pytestmark` containing `pytest.mark.ops`, whether bare or inside a list |
| `test_pytest_markers.py::test_no_module_outside_the_ops_set_claims_the_marker` | grep every `tests/*.py` for `pytest.mark.ops` | only the four `_OPS_MODULES` match |
| `test_pytest_markers.py::test_every_subprocess_module_is_classified` | scan all `tests/test_*.py` for `subprocess.` | every hit is in `_OPS_MODULES` or `_NOT_OPS_BY_DESIGN` (**edge case**: a new subprocess-heavy module must fail this until classified) |
| `test_pytest_markers.py::test_ops_module_list_is_not_vacuous` | stat the four files, count `def test_` | all four exist; ≥100 test functions between them (**edge case**: a renamed module cannot silently empty the guard) |
| `test_pytest_markers.py::test_exemption_reasons_are_non_empty_and_modules_exist` | iterate `_NOT_OPS_BY_DESIGN` | every key is a real file, every value is a non-empty reason (**edge case**: an exemption added with `""` as its reason fails) |
| `test_pytest_markers.py::test_slow_label_is_applied_somewhere` | grep `tests/` for `@pytest.mark.slow` | ≥1 hit — a registered-but-unused marker is dead config |
| `test_ci_workflow.py::test_test_api_runs_the_whole_backend_suite_unfiltered` | read `test-api`'s recipe body | no ` -m ` flag anywhere in it |
| `test_ci_workflow.py::test_test_api_fast_deselects_exactly_ops` | read `test-api-fast`'s body | contains `-m "not ops"` and `-n auto` |
| `test_ci_workflow.py::test_test_api_ops_selects_ops_and_runs_serially` | read `test-api-ops`'s body | contains `-m ops`, does not contain `-n ` (**edge case**: someone "optimising" the ops recipe with `-n auto` reintroduces the documented MSYS flake and fails here) |
| `test_ci_workflow.py::test_ci_runs_the_unfiltered_backend_suite` | `_invoked_recipes(ci.yml)` | contains `test-api`, does not contain `test-api-fast` |
| `test_ci_workflow.py::test_ci_api_reproducer_stays_unfiltered` | read `ci-api`'s body | names `test-api`, not `test-api-fast` |
| `test_ci_workflow.py::test_check_fast_stays_inside_the_600s_ceiling` (amended) | `_recipe_deps()` | `check-fast` == `["lint-api", "test-api-fast", "lint-web", "test-web"]`, and its transitive closure still intersects `_OVER_CEILING` in nothing |
| `test_ci_workflow.py::test_recipe_body_helper_reads_a_known_body` | `_recipe_body("test-api")` | anti-vacuity: contains `uv run pytest`, and does not bleed into the following `test-api-fast` recipe's `-m "not ops"` |

Manual, once, during Step 8: confirm `cd backend && uv run pytest -m ops --collect-only -q`
reports a non-zero count matching the four modules, and that
`cd backend && uv run pytest -m "not ops" --collect-only -q` plus that count equals the
unfiltered collection count — i.e. the two slices partition the suite with no test lost
between them.

## Verification

Per CLAUDE.md § Workflow — run each tier once, not once per step.

Step 4-scoped (the QA agent and Step 4 run only the files they touched):

```
cd backend && uv run pytest tests/test_pytest_markers.py tests/test_ci_workflow.py -x -q
```

Then, once, after the qa-boundary-tester handoff (`QA mode: review` — this change is test
configuration, justfile recipes and docs; there is no product behaviour to boundary-test):

```
just check-fast
just test-api-ops
```

`just test-api-ops` is mandatory here even though this plan does not edit `scripts/` — it
is the new recipe, and this run is the proof that `-m ops` selects a non-empty set that
passes serially. Both commands are well inside `/implement-plan`'s 600s ceiling.

No Playwright specs are reachable from this change, so no `just check-e2e-smoke` run is
needed. Do not run `just check-full`, `just test-e2e` or `just test-matrix` from inside the
plan run; `just check-full` remains the human's pre-push gate and is the command that
proves the full suite is still unfiltered.
