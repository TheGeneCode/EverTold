# Plan: Cut nightly E2E Actions minutes (skip already-green HEAD + bound the browser install)

## Context
`TheGeneCode/EverTold` is private, so Actions minutes are billed; October 2026 ran out. The
nightly `E2E` workflow was ~1513 of ~1850 minutes (82%): 24 of 27 scheduled runs re-tested a
`head_sha` that had already passed (`5160659` every night Oct 3–25, ~56 billed min each), and
on 2026-10-27 the `device-matrix` leg's `Install Playwright browsers` step hung 55 min until
the 60-min job timeout cancelled the run. This plan makes the nightly run a ~1-min no-op when
`main` has not moved since the last green run, and caps the browser install at 10 min.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Workflow being changed | `C:\Users\localuser\dev\evertold\.github\workflows\e2e.yml` (playwright job lines 21–112; browser install step lines 71–76) |
| Workflow pin tests (text-only, `re`, no YAML parser) | `C:\Users\localuser\dev\evertold\backend\tests\test_ci_workflow.py` — reuse `WORKFLOW_DIR`, `_uncommented_lines`, `_MATRIX_CALL`; place new tests after `test_e2e_workflow_disables_core_dump_capture_before_the_suite` (ends line 752) |
| Style precedent for a pin test on e2e.yml | `test_e2e_workflow_disables_core_dump_capture_before_the_suite` (lines 724–752): long "why" docstring with dated evidence, `code = "\n".join(_uncommented_lines(text))`, assertion messages that explain the invariant |
| Workflows table to update | `C:\Users\localuser\dev\evertold\README.md` line 141 (`e2e.yml` row) |
| `gh` CLI | Preinstalled on `ubuntu-latest`; authenticates from `GH_TOKEN` env |

No genekit involvement (CI YAML, not Python utility code).

## Approach
Add a tiny `changed` gate job ahead of `playwright`: on `workflow_dispatch` it always says run;
on `schedule` it asks `gh run list` for the `headSha` of the most recent **successful**
`e2e.yml` run and says skip only when that equals `$GITHUB_SHA`. Comparing against *success*
only means a failed or cancelled night re-runs the next night; a night the gate skipped still
concludes `success` at the same SHA, so the chain stays correct. The gate **fails open** — if
`gh` errors, `last` is empty and the suite runs (an API hiccup may cost minutes, never
coverage). `playwright` gets `needs: changed` + `if: needs.changed.outputs.run == 'true'`.
Change #2 is a step-level `timeout-minutes: 10` on the browser install.

**Deliberate deviation from the handoff draft:** `actions: read` is granted at the **gate
job's** `permissions:` rather than workflow-level. Job-level `permissions` replaces the
workflow block for that job, so the gate gets `actions: read` only and the `playwright` job
keeps exactly `contents: read` (least privilege — the job that runs third-party npm code never
gets an Actions-scoped token). The workflow-level `permissions: contents: read` stays as is.

Rejected: `paths:` filters / `push` trigger (the file's header explains why push is off);
caching Playwright browsers (bigger change, not requested); lowering the 60-min job timeout
(not requested; the step timeout addresses the observed hang).

## Implementation Steps
**Model profile:** 0 opus · 3 sonnet · 0 haiku

### Step 1 — Gate job + step timeout in `e2e.yml`
**Model:** sonnet — fully specified YAML edit with a pin-test backstop.

File: `C:\Users\localuser\dev\evertold\.github\workflows\e2e.yml`

**1a. Header comment (lines 3–4).** Replace with:
```yaml
# Deliberately not on push: the two Playwright suites run for tens of minutes and a gate
# that slow gets switched off. Nightly when main has moved since the last green run, plus on
# demand from the Actions tab (a manual dispatch always runs).
```

**1b. New first job under `jobs:`** (insert before `playwright:`, keep 2-space indent). Exact
content — note the comment style matches the file (why, with dated evidence):
```yaml
jobs:
  # Re-testing an unchanged commit was 24 of 27 nightly runs in October 2026 (~56 billed
  # minutes each on a private repo). Compare HEAD with the last *successful* run only, so a
  # red or cancelled night is retried the next night. A night this gate skips still ends
  # `success` at the same SHA, so the comparison stays correct the night after.
  # backend/tests/test_ci_workflow.py pins this gate.
  changed:
    name: Has main moved since the last green run?
    runs-on: ubuntu-latest
    timeout-minutes: 2
    # Job-level, so it replaces the workflow's `contents: read` for this job only: the
    # Playwright job never gets an Actions-scoped token.
    permissions:
      actions: read
    outputs:
      run: ${{ steps.decide.outputs.run }}
    steps:
      - name: Compare HEAD with the last green run
        id: decide
        env:
          GH_TOKEN: ${{ github.token }}
        run: |
          if [ "$GITHUB_EVENT_NAME" = "workflow_dispatch" ]; then
            echo "Manual dispatch: running the suite."
            echo "run=true" >> "$GITHUB_OUTPUT"
            exit 0
          fi
          # Fail open: if gh errors, last stays empty and the suite runs. An API hiccup may
          # cost one night of minutes, never one night of coverage.
          last=$(gh run list -R "$GITHUB_REPOSITORY" -w e2e.yml -s success -L 1 --json headSha -q '.[0].headSha') || last=""
          echo "last green: ${last:-none}, head: $GITHUB_SHA"
          if [ "$last" = "$GITHUB_SHA" ]; then
            echo "run=false" >> "$GITHUB_OUTPUT"
          else
            echo "run=true" >> "$GITHUB_OUTPUT"
          fi
```
Invariants for this block:
- **Never write the word `just` followed by whitespace on an uncommented line** (step names,
  `echo` text): `test_every_just_invocation_resolves` reads it as a recipe call and fails.
  The text above is clean; keep it that way if wording is adjusted.
- None of `_FORBIDDEN_DIRECT_COMMANDS` (`uv run pytest`, `npx playwright test`, `npm test`, …)
  may appear anywhere, comments included.
- No `actions/checkout` in this job (nothing to read from the tree).
- The `|| last=""` fallback is required: Actions' default shell is `bash -e`, so an
  unguarded failing `$(gh …)` would fail the gate, skip `playwright` (a failed `needs`
  skips dependants) and lose the night's coverage.
- No `-b`/`--branch` filter: a SHA that passed on any ref has passed. An empty list makes
  `-q` print empty/`null`, which never equals a SHA → runs (first-ever run is correct).

**1c. `playwright` job** — add two keys directly after `name: Playwright (${{ matrix.suite }})`:
```yaml
    needs: changed
    if: needs.changed.outputs.run == 'true'
```

**1d. Browser install step (lines 71–76)** — add a comment line to the existing comment block
and a step-level timeout:
```yaml
      # chromium covers desktop-chromium / android-pixel / laptop-small; webkit covers
      # mobile-iphone / ipad / the 200pct iPhone pass. --with-deps installs the system
      # libraries the runner image does not ship. Normally ~1 min; on 2026-10-27 it hung for
      # 55 and the job's 60-min timeout cancelled the run, so it gets its own bound.
      - name: Install Playwright browsers
        working-directory: frontend
        timeout-minutes: 10
        run: npx playwright install --with-deps chromium webkit
```
Leave everything else (matrix, `just ${{ matrix.recipe }}`, coredump step ordering, upload
step, concurrency) untouched.

### Step 2 — Pin tests in `test_ci_workflow.py`
**Model:** sonnet — new tests modeled on the existing coredump pin test in the same file.

File: `C:\Users\localuser\dev\evertold\backend\tests\test_ci_workflow.py`. Append a new section
after line 752 (end of `test_e2e_workflow_disables_core_dump_capture_before_the_suite`):

```python
# --- Nightly-minutes guards -----------------------------------------------------------------
# EverTold is a private repo, so Actions minutes are billed. In October 2026 the nightly E2E
# run was 82% of all minutes used: it re-tested an unchanged HEAD 24 nights out of 27, and one
# hung browser install burned a whole 60-minute job. These pin the two fixes.

# A step block: its `- name:` line through every following line that does not start the next
# list item. Comment lines between steps are swept in, which is harmless for key lookups.
def _step_block(text: str, name: str) -> str:
    """The lines of the workflow step whose `name:` is exactly `name`, verbatim."""
    match = re.search(
        rf"^(?P<indent>[ \t]*)- name: {re.escape(name)}[ \t]*\n(?P<body>(?:(?![ \t]*- ).*\n?)*)",
        text,
        re.MULTILINE,
    )
    assert match is not None, f"step `{name}` not found"
    return match["body"]
```
(Adjust the helper's placement/comment to match the file — helpers in this file sit above
their tests with a docstring; a module-level comment above the `def` is fine.)

Tests (names and assertions; docstrings in the file's explain-the-why style, citing the
October 2026 numbers):

1. `test_step_block_helper_stops_at_the_next_step()` — anti-vacuity, synthetic text:
   ```python
   text = (
       "      - name: First\n"
       "        timeout-minutes: 3\n"
       "        run: echo a\n"
       "      - name: Second\n"
       "        run: echo b\n"
   )
   body = _step_block(text, "First")
   assert "timeout-minutes: 3" in body
   assert "Second" not in body and "echo b" not in body
   ```
2. `test_e2e_suite_waits_on_the_unchanged_head_gate()` — `text = (WORKFLOW_DIR / "e2e.yml")
   .read_text(encoding="utf-8")`, `code = "\n".join(_uncommented_lines(text))`; assert in
   `code`: `"  changed:\n"`, `"needs: changed"`, `"if: needs.changed.outputs.run == 'true'"`,
   `"gh run list"`, `"-w e2e.yml"`, `"-s success"` (message: comparing against any status
   would let a red night suppress the retry), `'"$GITHUB_EVENT_NAME" = "workflow_dispatch"'`
   (manual dispatch must always run), `"actions: read"`, `"GH_TOKEN: ${{ github.token }}"`.
   Also assert `code.index("  changed:\n") < code.index("  playwright:\n")`.
3. `test_e2e_gate_fails_open_when_gh_errors()` — assert `'|| last=""'` in `code`; message
   explains `bash -e` + skipped `needs` dependants would silently drop a night's coverage.
4. `test_e2e_playwright_job_keeps_a_contents_only_token()` — slice `code` from
   `"  playwright:\n"` to end; assert `"actions: read"` not in that slice (least privilege:
   the job that runs npm dependencies never gets the Actions-scoped token).
5. `test_e2e_browser_install_has_its_own_timeout()` — `body = _step_block(text, "Install
   Playwright browsers")`; `m = re.search(r"^\s*timeout-minutes:\s*(\d+)\s*$", body,
   re.MULTILINE)`; assert `m is not None`; assert `1 <= int(m[1]) <= 15` (message cites the
   55-min hang on 2026-10-27 against a normal ~1 min; anything near the job's 60 recreates it).
   Also assert `"npx playwright install --with-deps chromium webkit"` in `body` (the helper
   found the right step).

Run only this file after writing: `cd backend; uv run pytest tests/test_ci_workflow.py -q`
(all existing tests must stay green — especially `test_every_just_invocation_resolves[e2e.yml]`,
`test_workflows_never_invoke_a_check_command_directly[e2e.yml]`,
`test_e2e_workflow_runs_both_playwright_suites`, and the coredump test).

### Step 3 — README workflows table
**Model:** sonnet — one-line doc edit.

File: `C:\Users\localuser\dev\evertold\README.md`, line 141. Change the trigger cell from
`Nightly at 07:17 UTC, manual dispatch` to
`Nightly at 07:17 UTC when `main` has moved since the last green run; manual dispatch always runs`.
Append to the description cell: ` A one-minute gate job skips the suites when HEAD already
passed. The browser install is capped at 10 min.` Keep the rest of the row verbatim.
No other doc needs changing: the "every night" coverage claims in `docs/TEST-PERFORMANCE.md`
§T5 and the `justfile` still hold per commit — every commit on `main` is still tested by the
nightly matrix once, which is what those claims rely on.

## Tests
Shared fixture/helpers: none beyond `test_ci_workflow.py`'s own module-level constants and
helpers (`WORKFLOW_DIR`, `_uncommented_lines`, new `_step_block`).

| Test name | Setup | Expected |
|---|---|---|
| `test_step_block_helper_stops_at_the_next_step` | Synthetic two-step YAML string | Body of `First` has its timeout, contains nothing of `Second` |
| `test_e2e_suite_waits_on_the_unchanged_head_gate` (happy path) | Real `e2e.yml`, comments stripped | Gate job exists before `playwright`; `needs`/`if` wiring, `-s success`, dispatch override, `actions: read`, `GH_TOKEN` present |
| `test_e2e_gate_fails_open_when_gh_errors` (edge: API failure) | Real `e2e.yml` | `|| last=""` fallback present |
| `test_e2e_playwright_job_keeps_a_contents_only_token` (edge: privilege leak) | Real `e2e.yml`, slice from `playwright:` | No `actions: read` in the playwright job |
| `test_e2e_browser_install_has_its_own_timeout` (edge: hang) | Real `e2e.yml`, `_step_block` | Step has `timeout-minutes` in `[1, 15]`, block is the real install step |
| Existing `test_every_just_invocation_resolves[e2e.yml]` | Unchanged | Still green — proves no "just " slipped into gate names/echo |

QA handoff for `/implement-plan`: **`QA mode: review`** (CI config + text pin tests). Highest
risk: the gate's shell under `bash -e` (fail-open), `needs.changed.outputs.run` string
comparison (`'true'` quoted), and the word "just" on uncommented lines.

## Verification
- Scoped (Step 2, touched file only): `cd backend; uv run pytest tests/test_ci_workflow.py -q`
- Once, after the QA handoff: `just check-fast`
- Not needed: `just test-api-ops` (no `scripts/`, `ops/`, `docker-compose*.yml` or deploy
  config touched), `just test-matrix-fast` (no layout). Never `just check-full` from the plan run.

Post-merge smoke (only after the user commits and pushes — do not commit/push without their
say-so):
1. `gh workflow run e2e.yml -R TheGeneCode/EverTold` → in the run's `changed` job log expect
   `Manual dispatch: running the suite.`; both `Playwright (functional)` and
   `Playwright (device-matrix)` legs run.
2. Next scheduled night with no new commit on `main` after a green run:
   `gh run list -R TheGeneCode/EverTold -w e2e.yml -L 1` then `gh run view <id>` → `changed`
   job logs `last green: <sha>, head: <same sha>`, both Playwright legs show **skipped**, run
   concludes `success`, ~1 billed minute.
3. After a new commit lands on `main`: the next scheduled run logs differing SHAs and runs both
   legs.
4. Optional measurement: `python -I C:\Users\localuser\AppData\Local\Temp\claude\C--Users-localuser-dev\9cc5ad4b-6b14-4edf-b109-93511ab5859d\scratchpad\usage.py 2026-11-01`
   at month end to confirm E2E minutes dropped (expected ~200/month vs ~1513).
