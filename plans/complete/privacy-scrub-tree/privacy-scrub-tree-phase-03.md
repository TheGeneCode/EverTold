## Phase Context
Phase 3 of 3 (strategy: `plans/privacy-scrub-tree/strategy-privacy-scrub-tree.md`). Phase 1
built `scripts/privacy_scan.py` / `just privacy-scan` (untracked `.publish-denylist`, masked
output, `--staged` / `--message-file` / `--history`); phase 2 scrubbed HEAD to
`privacy-scan: 0 hits` and deleted `ops/nas-canonical/`. This phase switches the guards on:
gitleaks config + CI job, and one consolidated hook directory running formatter → gitleaks →
denylist scan, plus a commit-msg scan. It ends by handing notes to release phases 2 and 6.
Run after `privacy-scrub-tree-phase-02.md` is complete and green. Sized for one
`/implement-plan` session; if interrupted, re-run `/implement-plan <this file>` — it resumes
from its checkpoint.

**Never write a private value into a tracked file; never `cat`/Read `.publish-denylist`.** Hook
tests use fictional values only (`zz-private-sibling`).

# Plan: Guards on — gitleaks config, CI secret scan, consolidated git hooks

## Context
HEAD is clean; nothing yet stops the next commit from reintroducing a private string or a
secret. Today `.githooks/pre-commit` runs gitleaks (hard-fails if not installed) but is only
active when a clone sets `core.hooksPath` by hand, while `just install-hooks` copies the
formatter hook into `.git/hooks` — which git ignores once `core.hooksPath` is set (the
maintainer's clone), so the formatter hook is dead there. CI has no secret scan at all.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Current gitleaks hook (`gitleaks git --pre-commit --staged --redact --no-banner -l error`) | `.githooks/pre-commit` |
| Formatter hook (bash, `readarray`, `just fix-api` / `fix-web`, re-stages) | `scripts/pre-commit` |
| Hook install recipes | `justfile` `setup` (≈ line 23), `install-hooks` (≈ line 30) |
| CI gate + pinned actions (`actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1`, `extractions/setup-just@53165ef7e734c5c07cb06b3c8e7b647c5aa16db3 # v4`) | `.github/workflows/ci.yml` |
| Pinned `ci.yml` recipe set | `backend/tests/test_ci_workflow.py::test_ci_workflow_runs_the_local_gate` |
| Auto-merge waits on workflows by name (`CI` already listed; a job inside `ci.yml` needs no change) | `backend/tests/test_ci_workflow.py::test_dependabot_auto_merge_waits_on_every_pull_request_workflow` |
| Subprocess-module classification | `backend/tests/test_pytest_markers.py` `_OPS_MODULES` |
| LF-only file list | `.gitattributes` |
| Known gitleaks fixture hits (F6): `generic-api-key` on a `token_hash="…"` line in `backend/tests/test_checkpoint_store.py` and a `$Token = "…"` line in `backend/tests/test_ops_deploy_scripts.py` (4 hits across 3 historical commits) | `plans/public-release/README.md` F6 |
| Scanner modes | `scripts/privacy_scan.py --staged`, `--message-file PATH` |

## Approach
Gitleaks keeps its default ruleset (`[extend] useDefault = true`) with two global allowlists
scoped by **rule + path + line regex** (AND) — not by commit SHA, so phase 6's rewritten
history stays allowlisted. CI gets a `secrets` job inside `ci.yml` that installs a
checksum-pinned gitleaks release binary and runs `just secret-scan` over full history; the
official action was rejected because it runs its own command (breaking the "every CI check is a
`just` recipe" invariant `test_ci_workflow.py` enforces) and needs a licence for org repos.
Hooks consolidate into `.githooks/` (human decision): `install-hooks` sets `core.hooksPath`,
the formatter moves to `scripts/format-staged.sh` and is called from `.githooks/pre-commit`.
Missing gitleaks or `uv` degrades to a warning (CI still scans); a missing denylist skips
silently, so contributors pay nothing.

## Implementation Steps
**Model profile:** 0 opus · 7 sonnet · 0 haiku

### Step 1 — `.gitleaks.toml`
**Model:** sonnet — config verified by `just secret-scan` on real history.

Create repo-root `.gitleaks.toml` (gitleaks ≥ 8.25 syntax; local is 8.30.1):
```toml
# Gitleaks config: default rules plus two fixture allowlists. Allowlisted by rule + path +
# line shape (condition AND), never by commit SHA, so the release phase-6 history rewrite
# (new SHAs) stays allowlisted. Add a fixture here only with a reason; a real-looking value
# in a test should be generated at runtime instead.
title = "Evertold gitleaks config"

[extend]
useDefault = true

[[allowlists]]
description = "Fixture: fake CheckpointStore token_hash literal in a unit test, never a credential"
targetRules = ["generic-api-key"]
condition = "AND"
paths = ['''^backend[\\/]tests[\\/]test_checkpoint_store\.py$''']
regexTarget = "line"
regexes = ['''token_hash\s*=\s*"''']

[[allowlists]]
description = "Fixture: the deliberately unsafe `$Token = \"...\"` line the no-hardcoded-secret guard must reject"
targetRules = ["generic-api-key"]
condition = "AND"
paths = ['''^backend[\\/]tests[\\/]test_ops_deploy_scripts\.py$''']
regexTarget = "line"
regexes = ['''Token\s*=\s*"''']
```
Verify with `gitleaks git --config .gitleaks.toml --redact --no-banner .` → `no leaks found`.
If a hit remains, inspect it with `-f json -r <scratch file>` (redacted) and widen only the
line regex — never add a `commits` allowlist.

### Step 2 — Recipes
**Model:** sonnet — small justfile edits guarded by `test_ci_workflow.py`.

`justfile`:
- Replace `install-hooks` body and comment:
  ```
  # Point git at the tracked hook dir (.githooks/): pre-commit = format staged files
  # (scripts/format-staged.sh) -> gitleaks staged scan -> local denylist scan; commit-msg =
  # denylist scan of the message. Once per clone; `just setup` runs it.
  install-hooks:
      git config core.hooksPath .githooks
  ```
- Update the `setup` comment ("…and the git hooks").
- Add, next to `privacy-scan`:
  ```
  # Secret scan of the full git history with the repo's .gitleaks.toml (fixture allowlists
  # inside). CI's `secrets` job runs exactly this. Needs gitleaks on PATH
  # (winget install Gitleaks.Gitleaks / brew install gitleaks).
  secret-scan:
      gitleaks git --config .gitleaks.toml --redact --no-banner .
  ```

### Step 3 — Hooks
**Model:** sonnet — shell scripts with functional tests in Step 5.

- `git mv scripts/pre-commit scripts/format-staged.sh`; update its header comment (now called by
  `.githooks/pre-commit`; no longer copied into `.git/hooks`). Body unchanged.
- Rewrite `.githooks/pre-commit` (bash, `#!/usr/bin/env bash`, `set -euo pipefail`):
  ```bash
  # Pre-commit gate, enabled by `just install-hooks` (core.hooksPath=.githooks).
  # 1. Format staged backend/frontend files (CI rejects formatting drift before tests run).
  # 2. gitleaks on the staged diff. Missing gitleaks only warns: CI's `secrets` job is the gate.
  # 3. Maintainer-only denylist scan (.publish-denylist, untracked). Absent file = no-op.
  root="$(git rev-parse --show-toplevel)"
  bash "$root/scripts/format-staged.sh"

  if command -v gitleaks >/dev/null 2>&1; then
      gitleaks git --pre-commit --staged --redact --no-banner -l error --config "$root/.gitleaks.toml" "$root" \
        || { echo "pre-commit: possible secret staged (gitleaks). False positive: add '# gitleaks:allow' to the line, or a path+line allowlist in .gitleaks.toml."; exit 1; }
  else
      echo "pre-commit: WARNING gitleaks not installed - staged secret scan skipped (CI still runs it)." >&2
  fi

  if [ -f "$root/.publish-denylist" ]; then
      if command -v uv >/dev/null 2>&1; then
          uv run --no-project --python 3.13 python "$root/scripts/privacy_scan.py" --repo "$root" --staged \
            || { echo "pre-commit: staged change contains a denylisted private string (value masked above)."; exit 1; }
      else
          echo "pre-commit: WARNING uv not installed - denylist scan skipped." >&2
      fi
  fi
  ```
  (Exit code 2 from the scanner — bad denylist — also blocks, which is correct.)
- New `.githooks/commit-msg` (bash, same header style): if `$root/.publish-denylist` exists and
  `uv` is on PATH, run `privacy_scan.py --repo "$root" --message-file "$1"`; non-zero → print
  `commit-msg: message contains a denylisted private string (value masked above).` and exit 1.
  Missing `uv` → warning, exit 0.
- `.gitattributes`: add `.githooks/* text eol=lf` (with a comment: hooks run under sh/bash; a
  CRLF shebang breaks them). `scripts/format-staged.sh` is already covered by `*.sh`.
- `git update-index --chmod=+x .githooks/pre-commit .githooks/commit-msg scripts/format-staged.sh`
  (Linux git ignores non-executable hooks).
- Run `just install-hooks` once in this clone.

### Step 4 — CI `secrets` job
**Model:** sonnet — YAML plus a one-line test update.

In `.github/workflows/ci.yml`, add a job after `frontend` (keep the file's comment style):
```yaml
  secrets:
    name: Secret scan (gitleaks, full history)
    runs-on: ubuntu-latest
    timeout-minutes: 10
    env:
      GITLEAKS_VERSION: '8.30.1'
      # sha256 of gitleaks_${GITLEAKS_VERSION}_linux_x64.tar.gz, from that release's
      # gitleaks_${GITLEAKS_VERSION}_checksums.txt. Bump both together.
      GITLEAKS_SHA256: '<filled in at implement time>'
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          # Full history: the scan covers every commit, not just the merge ref.
          fetch-depth: 0
      - uses: extractions/setup-just@53165ef7e734c5c07cb06b3c8e7b647c5aa16db3 # v4
      # Release binary pinned by checksum rather than gitleaks-action: the action runs its own
      # command (this workflow only runs `just` recipes, see test_ci_workflow.py) and needs a
      # licence key on org-owned repos.
      - name: Install gitleaks
        run: |
          cd "$RUNNER_TEMP"
          curl -fsSLo gitleaks.tgz "https://github.com/gitleaks/gitleaks/releases/download/v${GITLEAKS_VERSION}/gitleaks_${GITLEAKS_VERSION}_linux_x64.tar.gz"
          echo "${GITLEAKS_SHA256}  gitleaks.tgz" | sha256sum -c -
          mkdir -p bin && tar -xzf gitleaks.tgz -C bin gitleaks
          echo "$RUNNER_TEMP/bin" >> "$GITHUB_PATH"
      - name: Secret scan
        run: just secret-scan
```
Get the checksum with `gh release download v8.30.1 -R gitleaks/gitleaks -p "gitleaks_8.30.1_checksums.txt" -D <scratch dir>` and copy the `linux_x64.tar.gz` line's hash (do not commit the download). In `backend/tests/test_ci_workflow.py::test_ci_workflow_runs_the_local_gate`, add `"secret-scan"` to the expected set and mention it in the docstring ("six gate recipes plus the secret scan").

### Step 5 — Hook tests
**Model:** sonnet — rows in the Tests table; harness modelled on `test_nas_checkpoint_script.py`.

Create `backend/tests/test_git_hooks.py`, `pytestmark = pytest.mark.ops` (subject is shell
hooks reached through bash/git), and add it to `_OPS_MODULES` in
`backend/tests/test_pytest_markers.py`. Fixture `hook_repo(tmp_path)`: `git init -q -b main`,
local user.name/email (`example.test`), `commit.gpgsign false`; copy `.githooks/`,
`scripts/format-staged.sh`, `scripts/privacy_scan.py`, `.gitleaks.toml` into it;
`git config core.hooksPath .githooks`. Commits stage only `notes.txt` (no backend/frontend
paths, so the formatter is a no-op and `just` is not needed). Control gitleaks presence via
`PATH`: build a PATH containing only `git`'s, `bash`'s and `uv`'s directories (from
`shutil.which`) for the "missing" case. Skip the module when `bash` or `git` is unavailable;
skip the denylist rows when `uv` is unavailable; skip the gitleaks-present row when gitleaks is not.

### Step 6 — Docs
**Model:** sonnet — factual updates only (README rewrite is release phase 4).

- `README.md` ≈ lines 57-78: `just setup` installs the git hooks via `core.hooksPath`; describe
  the three pre-commit stages and commit-msg in 3-4 sentences; gitleaks recommended
  (`winget install Gitleaks.Gitleaks`), optional; update the `setup` / `install-hooks` rows; add
  rows for `just secret-scan` and `just privacy-scan` ("maintainer-only: needs an untracked
  `.publish-denylist`; skips otherwise").
- `git grep -n -E 'scripts/pre-commit|install-hooks|hooksPath'` across `README.md`, `docs/`,
  `.claude/CLAUDE.md`, `justfile` → no stale reference to `scripts/pre-commit` or to copying into `.git/hooks`.

### Step 7 — Hand-off notes to release phases 2 and 6
**Model:** sonnet — prose, no values.

- Prepend to `plans/public-release/phase-02-app-security-pass.md` (top of file) a
  `## Notes for future plans (from phase 1)` section: entry points (`just privacy-scan`,
  `just secret-scan`, `.gitleaks.toml` allowlist policy, hooks in `.githooks/`), NAS scripts now
  require `EVERTOLD_NAS_HOST/USER` via env or `.env` (`scripts/lib/NasConfig.ps1`), gotcha:
  agents must never print `.publish-denylist`; new plans must use repo-relative paths or the
  pre-commit denylist scan will block them.
- Append to `plans/public-release/phase-06-history-rewrite-go-public.md` a
  `## Notes from phase 1` section: copy the strategy's `## Dropped from HEAD` list (add these
  paths to `--invert-paths`); `.publish-denylist` lines accept an optional `==>REPLACEMENT`
  suffix so the same file can feed `--replace-text`; `privacy_scan.py --repo <scratch clone>
  --denylist <working repo>/.publish-denylist --history` is the verify command;
  `.gitleaks.toml` allowlists are SHA-independent.
- Mark release phase 1 done in `plans/public-release/README.md`'s phase table (add a ✓ to the
  Outcome cell); leave the findings table as is.

## Tests
File: `backend/tests/test_git_hooks.py` (ops) + the one-line edit in `backend/tests/test_ci_workflow.py`.

| Test | Setup | Expected |
|---|---|---|
| `test_hooks_parse` (parametrize `pre-commit`, `commit-msg`, `scripts/format-staged.sh`) | `bash -n <file>` | exit 0 |
| `test_hooks_are_executable_in_the_index` | `git ls-files -s .githooks scripts/format-staged.sh` in the real repo | every mode `100755` |
| `test_install_hooks_sets_core_hooks_path` | text of the `install-hooks` recipe body | contains `git config core.hooksPath .githooks`, no `.git/hooks` copy |
| `test_commit_passes_without_gitleaks_with_warning` | PATH without gitleaks, no denylist, stage clean `notes.txt` | commit succeeds; stderr contains `gitleaks not installed` |
| `test_commit_without_denylist_is_silent_noop` | gitleaks absent, no `.publish-denylist` | commit succeeds; output has no `privacy-scan` line |
| `test_staged_denylisted_string_blocks_commit_masked` | `.publish-denylist` = `zz-private-sibling`; `notes.txt` contains it | commit fails; output contains `z***`, not the value; `git log` has no new commit |
| `test_commit_message_denylisted_string_blocked` | clean file; message contains the value | commit fails via commit-msg; value absent from output |
| `test_gitleaks_blocks_staged_secret` (skip if gitleaks absent) | `notes.txt` with a generated AWS-key-shaped string built at runtime (`"AKIA" + "A"*16` style, not a literal in source) | commit fails with the gitleaks message |
| `test_ci_workflow_runs_the_local_gate` (edited) | — | set now includes `secret-scan` |

## Verification
- `just check-fast`
- `just test-api-ops` (touches `scripts/`, hooks, CI config).
- `just secret-scan` → `no leaks found`.
- `just privacy-scan` → `privacy-scan: 0 hits`.
- `git config core.hooksPath` → `.githooks`; `bash .githooks/pre-commit` with nothing staged → exit 0.
- After the human pushes (not part of the plan run): the `CI / Secret scan` job is green on GitHub.
