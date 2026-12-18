# Plan: Publish Evertold — history rewrite, new public repo, v1.0.0

## Context
Release phase 6 (`plans/public-release/phase-06-history-rewrite-go-public.md`, findings F1–F5,
F13 in `plans/public-release/README.md`). HEAD is already clean (phase 1), but history is not:
on 2026-12-18 `just privacy-scan --history` reported 921 hits — 583 blob content, 169 author,
169 committer, 0 message/path/ref — across 4 denylist entries, plus 2 deleted cookie-jar files.
This plan builds the local, reversible half (a scripted rewrite into a scratch clone that
verifies itself) and a human-run, gate-by-gate checklist for the outward-facing half
(rename, new repo, settings, NAS re-point, go public, tag).

**Prerequisite:** `plans/publish-ready-docs/` (all four phases) is complete and committed.
Those phases remove public pointers to the private tracking docs, and make the Steward
runbooks generic and plain. Gate 0 rewrites committed HEAD once, so that work lands first.
Otherwise it would need a second rewrite run, or would ship as ordinary commits after the
rewrite.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Denylist parsing, `DenylistError`, history scan (blobs, paths, messages, idents, refs) | `scripts/privacy_scan.py` (`parse_denylist`, `main`, `_build_parser`, `_error`) |
| Scanner unit/fixture tests, fixture constants `SIBLING`, `IP`, `EMAIL` | `backend/tests/test_privacy_scan.py` |
| Real git-bash resolution on Windows (avoid the WSL stub) | `backend/tests/test_nas_scripts_functional.py:65-79` (`_resolve_bash`, `BASH`) |
| `ops` marker definition | `backend/pyproject.toml` `[tool.pytest.ini_options]` markers |
| Recipe pattern for a script with positional args | `justfile` `privacy-scan` recipe (`set positional-arguments := true`, `windows-shell := ["sh","-c"]`) |
| Secret scan with fixture allowlists (SHA-independent) | `justfile` `secret-scan`, `.gitleaks.toml` |
| Paths dropped from HEAD by phase 1 | `plans/complete/privacy-scrub-tree/strategy-privacy-scrub-tree.md` § Dropped from HEAD |
| Private tracking docs (untracked + gitignored, must also leave history) | `.gitignore` block "Maintainer's private tracking docs"; guard `test_private_docs_are_ignored_and_unlinked` in `backend/tests/test_docs_structure.py` |
| NAS updater: hard-resets onto origin, alerts on divergence, rebuilds when stamp ≠ HEAD | `scripts/nas-update.sh` (fetch/reset block, `STAMP_FILE`) |
| Update verify steps (logs, health, sixty-second app check), stamp rule | `docs/ops/UPDATE.md` § By hand steps 1, 4–6, and § If something goes wrong → Forcing a rebuild |
| Backup freshness | `docs/ops/BACKUPS.md` § Reading the status files |
| GitHub settings list | phase 6 prompt § Notes from phase 2 (items 1–5) |
| Untracked inputs already ignored | `.gitignore` line `.publish-*` |

## Approach
`scripts/publish_rewrite.sh` makes a fresh `--no-local --single-branch` clone of `main` into
a scratch directory **next to** the repo (`../evertold-publish/evertold`). It runs a single
`git filter-repo` pass there (`--mailmap`, `--replace-text`, `--replace-message`,
`--invert-paths`), then runs seven checks. It never pushes and never touches the source repo.

The replace-text file is generated from `.publish-denylist` by a new
`privacy_scan.py --emit-replace-text PATH` mode, so the rewrite and the scan share one parser.
Two semantic gaps would otherwise make the rewrite miss what the scan finds:
- filter-repo applies plain/`literal:` lines **case-sensitively** and **before** every regex
  line. The scanner matches literals case-insensitively.
- Python on Windows writes `\r\n` to a redirected stdout, and a `\r` would end up inside the
  pattern.

So every literal is emitted as `regex:(?i)<escaped>`, and the file is written by Python with
`newline="\n"`.

The strongest check is that the rewritten `HEAD^{tree}` equals the source `HEAD^{tree}`
byte for byte. HEAD already scans clean, so no replacement can match it. If the trees are
equal, `just check-fast` on the source commit is proof for the rewritten HEAD as well.

**Deviations from the phase-6 prompt:**
- No `just check-fast` inside the scratch clone. It would need a second `npm ci`/`uv sync`
  and proves nothing beyond tree equality.
- The replace file lives at `<scratch>/replace.txt`, not `.publish-replace.txt` in the repo.
  That leaves one fewer copy of the private strings in the working tree.

**Design decisions:**
- **New repo name.** The new repo takes the name `TheGeneCode/EverTold` after the old one
  is renamed `EverTold-private`. Every in-tree URL already uses that name (README badge and
  clone line, QUICKSTART, DEPLOY, `config.py`, `about.ts`, `.env.example`, SECURITY,
  CODE_OF_CONDUCT, issue template, CHANGELOG), so no URL edits are needed.
- **Re-point everything first.** Reusing the name breaks GitHub's rename redirect. So the
  checklist re-points the NAS and every local clone to `EverTold-private` explicitly, right
  after the rename and **before** the new repo exists. Otherwise a stray `git push` from an
  unrewritten clone would publish the old history.
- **Rejected:** force-pushing over the old repo (F13: `refs/pull/*` keeps old SHAs
  fetchable), and a fresh clone on the NAS (`.env` and `data/` live inside the clone; an
  in-place `set-url` + the updater's hard reset leaves untracked files alone).

## Implementation Steps
**Model profile:** 1 opus · 5 sonnet · 0 haiku

### Step 1 — `--emit-replace-text` mode in the scanner
**Model:** sonnet — small, fully specified addition with pure tests
`scripts/privacy_scan.py`:
- Module docstring: add a `--emit-replace-text PATH` bullet under "Source sets" (rename the
  heading "Modes"):
  > translate the denylist into a `git filter-repo --replace-text` / `--replace-message`
  > file at PATH (LF line endings). Plain and `literal:` entries become
  > `regex:(?i)<re.escape(literal)>` because filter-repo matches literals case-sensitively
  > and applies them before all regexes. This keeps "the rewrite removes what the scan
  > finds" true and makes lines apply in file order. Put a longer entry before a shorter
  > one it contains. A missing or empty denylist is exit 2 here, not SKIPPED: an empty
  > replace file would make the rewrite a silent no-op.
- New pure function after `parse_denylist`:
  ```python
  def to_replace_text(text: str) -> str:
      """Denylist text -> filter-repo expressions file content (see module docstring)."""
      parse_denylist(text)  # same validation and line-numbered errors as the scanner
      out: list[str] = []
      for raw in text.split("\n"):
          line = raw.strip()
          if not line or line.startswith("#"):
              continue
          body, sep, replacement = line.rpartition("==>") if "==>" in line else (line, "", "")
          body, replacement = body.strip(), replacement.strip()
          if body.startswith("regex:"):
              out.append(body + (f"==>{replacement}" if sep else ""))  # same re semantics both sides
              continue
          literal = body[len("literal:") :] if body.startswith("literal:") else body
          suffix = f"==>{replacement.replace(chr(92), chr(92) * 2)}" if sep else ""  # re.sub template
          out.append(f"regex:(?i){re.escape(literal)}{suffix}")
      return "".join(f"{line}\n" for line in out)
  ```
  (Entries without `==>` keep filter-repo's default replacement `***REMOVED***`.)
- `_build_parser`: add to the existing mutually exclusive `mode` group
  `mode.add_argument("--emit-replace-text", type=Path, metavar="PATH", help="write a filter-repo replace-text file")`.
- `main`: keep the read denylist text in a local `text: str = ""`. Immediately after parsing
  entries, before the SKIPPED branch:
  - If `args.emit_replace_text is not None`:
    - If there are no entries, `return _error(f"no denylist entries at {denylist}: refusing to emit an empty replace-text file", entries)`.
    - Otherwise call
      `args.emit_replace_text.write_text(to_replace_text(text), encoding="utf-8", newline="\n")`,
      print `privacy-scan: wrote {len(entries)} expression(s)` and `return 0`.
  - The existing `except DenylistError` / `OSError` handlers already cover failures.
  - Never print an expression.
- Unit tests go in `backend/tests/test_privacy_scan.py` (see Tests; pure, no fixtures except
  `tmp_path` for the CLI cells).

### Step 2 — Shared test helpers for git fixtures and bash
**Model:** sonnet — mechanical extraction; existing tests are the backstop
Create `backend/tests/script_support.py` (plain module, not a test file; importable as
`from script_support import …` because `backend/tests/` has no `__init__.py` and pytest uses
the default prepend import mode):
- `resolve_bash() -> str`: move the body of `_resolve_bash` from
  `test_nas_scripts_functional.py` verbatim, docstring included. Add `BASH: str = resolve_bash()`.
- `git(repo: Path, *args: str, env: dict[str, str] | None = None) -> None`,
  `init_repo(path: Path) -> Path` and
  `commit(repo: Path, files: dict[str, str], message: str, env: dict[str, str] | None = None) -> None`:
  move `_git`, `_init` and `commit` from `test_privacy_scan.py` verbatim (rename only).
  Extend `commit` so that a value of `None` in `files` deletes that path
  (`dict[str, str | None]`; `target.unlink()`) — the rewrite test needs deletions.

Then update `test_nas_scripts_functional.py` (`from script_support import BASH`, delete
`_resolve_bash`/`BASH` definitions) and `test_privacy_scan.py` (import `git`, `init_repo`,
`commit`, adjust call sites). Run both files once to confirm no behaviour change.

### Step 3 — `scripts/publish_rewrite.sh` + `just publish-rewrite`
**Model:** opus — irreversible-history tooling with silent-failure modes (MSYS path
conversion, deleting the wrong directory, a rewrite that quietly matches nothing)

Create `scripts/publish_rewrite.sh` (bash, `#!/usr/bin/env bash`, `set -euo pipefail`, LF
endings).

**Header comment:**
- Purpose: release phase 6.
- Inputs: the untracked `.publish-denylist` and `.publish-mailmap` at the repo root.
- Output: a rewritten clone at `<scratch>/evertold`.
- It **never pushes and never modifies the source repo**.
- Exit codes: 0 all checks pass, 1 a check failed, 2 precondition/tool error.
- Next step: `plans/public-release/GO-PUBLIC-CHECKLIST.md`.

Usage: `scripts/publish_rewrite.sh [SCRATCH_DIR]`, run from inside the repo.

**Variables:**
```bash
SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
SOURCE=$(git rev-parse --show-toplevel)
SCRATCH=${1:-"$(dirname "$SOURCE")/evertold-publish"}   # sibling of the repo, survives temp cleaners
CLONE="$SCRATCH/evertold"
MARKER=".evertold-publish-scratch"
# Phase 1 § Dropped from HEAD + F5 cookie jars + the maintainer's private tracking docs
# (gitignored 2026-12-18; FUTURE-IDEAS.md lived at the root early on). A change here is a tree
# change: commit, then re-run.
DROP_PATHS=(ops/nas-canonical/ backend/tests/test_nas_canonical_drift.py backend/cookies.txt jar
  docs/BACKLOG.md docs/ENGINEERING-IMPROVEMENTS.md docs/FUTURE-IDEAS.md FUTURE-IDEAS.md
  docs/archive/)
# (backend/tests/test_docs_structure.py allowlists this file for naming the private docs.)
NOREPLY_RE='^([0-9]+\+)?[A-Za-z0-9._-]+(\[bot\])?@users\.noreply\.github\.com$|^noreply@github\.com$'
scan() { uv run --no-project --python 3.13 python "$SCRIPT_DIR/privacy_scan.py" "$@"; }
die() { echo "publish-rewrite: ERROR - $*" >&2; exit 2; }
```

**Preconditions** (all before creating anything; each failure is `die` with a fix hint):
- `git filter-repo --version >/dev/null 2>&1` (hint: `uv tool install git-filter-repo`).
- `command -v gitleaks` (hint: `winget install Gitleaks.Gitleaks` / `brew install gitleaks`).
- `command -v uv`.
- `[ -s "$SOURCE/.publish-denylist" ]` and `[ -s "$SOURCE/.publish-mailmap" ]`.
- `[ "$(git -C "$SOURCE" rev-parse --abbrev-ref HEAD)" = main ]`.
- If `git -C "$SOURCE" status --porcelain --untracked-files=no` is non-empty, **warn only**:
  "uncommitted changes are NOT part of the rewrite — it clones committed HEAD".

**Scratch handling:**
- If `$SCRATCH` exists, `rm -rf` it **only if** `$SCRATCH/$MARKER` exists. Otherwise
  `die "refusing to delete $SCRATCH: not created by publish_rewrite.sh"`.
- Then `mkdir -p "$SCRATCH"`, `touch "$SCRATCH/$MARKER"`.
- If `command -v cygpath` succeeds, set `SCRATCH=$(cygpath -m "$SCRATCH")` and recompute
  `CLONE`. Windows `git`/`python`/`gitleaks` then get `C:/…` paths, not `/c/…`.
- Refuse if the resolved scratch is the source or inside it:
  `case "$(cd "$SCRATCH" && pwd -P)/" in "$(cd "$SOURCE" && pwd -P)/"*) die ...; esac`.

**Pipeline:**
1. `PRE_HEAD=$(git -C "$SOURCE" rev-parse HEAD)`;
   `PRE_TREE=$(git -C "$SOURCE" rev-parse 'HEAD^{tree}')`;
   `PRE_COUNT=$(git -C "$SOURCE" rev-list --count HEAD)`;
   `echo "$PRE_HEAD" > "$SCRATCH/source-head"`.
2. `scan --denylist "$SOURCE/.publish-denylist" --emit-replace-text "$SCRATCH/replace.txt"
   || die "could not build the replace-text file"`;
   `cp "$SOURCE/.publish-mailmap" "$SCRATCH/mailmap"`.
3. `git clone --quiet --no-local --single-branch --branch main --no-tags "$SOURCE" "$CLONE"`.
   Single-branch drops `refs/heads/ci/*`, the Dependabot remote-tracking refs and
   `refs/agents/*` checkpoint refs.
4. Run the rewrite in a subshell, using relative paths so no path conversion is involved:
   ```bash
   ( cd "$CLONE" && git filter-repo --mailmap ../mailmap \
       --replace-text ../replace.txt --replace-message ../replace.txt \
       --invert-paths "${DROP_PATHS[@]/#/--path=}" )
   ```
   No `--force`: the fresh `--no-local` clone passes filter-repo's freshness check, and a
   failure there means something is wrong. filter-repo removes the `origin` remote itself.
5. `git -C "$CLONE" reflog expire --expire=now --all && git -C "$CLONE" gc --quiet --prune=now`.

**Checks** — run all of them, then decide. Use
`check() { local name=$1; shift; if "$@"; then echo "PASS $name"; else echo "FAIL $name"; fail=1; fi; }`
with small named functions for the multi-command checks:

| name | passes when |
|---|---|
| `no-remote` | `[ -z "$(git -C "$CLONE" remote)" ]` — nothing in the clone can push back to the source |
| `refs` | `git -C "$CLONE" for-each-ref --format='%(refname)'` is exactly `refs/heads/main` |
| `idents` | `git -C "$CLONE" log --all --format='%ae%n%ce' \| sort -u \| grep -Evc "$NOREPLY_RE"` is `0`; print `"$n non-noreply identities"`, **never the addresses** (guard `grep -c`'s exit 1 on zero with `\|\| true`) |
| `tree` | `git -C "$CLONE" rev-parse 'HEAD^{tree}'` = `$PRE_TREE` |
| `dropped-paths` | `git -C "$CLONE" log --all --format= --name-only -- "${DROP_PATHS[@]}"` is empty |
| `privacy-scan` | `scan --repo "$CLONE" --denylist "$SOURCE/.publish-denylist" --history` exits 0 (values already masked) |
| `gitleaks` | `( cd "$CLONE" && gitleaks git "${gl_args[@]}" --redact --no-banner . )` exits 0, where `gl_args=(--config .gitleaks.toml)` if `$CLONE/.gitleaks.toml` exists, else empty |

**Output:**
- Then print, as info only (not a gate):
  `commits: $PRE_COUNT -> $(git -C "$CLONE" rev-list --count HEAD) (filter-repo prunes commits emptied by dropped paths)`.
- If `fail=1`: print
  `publish-rewrite: FAILED — adjust .publish-denylist / .publish-mailmap and re-run (each run starts from a fresh clone); see GO-PUBLIC-CHECKLIST.md Gate 0`
  and exit 1.
- Otherwise print the clone path, `source HEAD $PRE_HEAD`, `rewritten HEAD <sha>`,
  `Nothing was pushed. Next: plans/public-release/GO-PUBLIC-CHECKLIST.md Gate 1.` and exit 0.

**`justfile`:** add after `secret-scan`:
```
# Release phase 6: rewrite history into a scratch clone (../evertold-publish by default) and
# verify it — never pushes. Needs git-filter-repo, gitleaks, uv and the untracked
# .publish-denylist + .publish-mailmap. Runbook: plans/public-release/GO-PUBLIC-CHECKLIST.md.
publish-rewrite *args:
    bash scripts/publish_rewrite.sh "$@"
```

### Step 4 — Integration test for the rewrite script
**Model:** sonnet — modeled on `test_nas_scripts_functional.py`'s subprocess style
Create `backend/tests/test_publish_rewrite.py`:
- `pytestmark = pytest.mark.ops`.
- Module-level skip unless `subprocess.run(["git", "filter-repo", "--version"], capture_output=True).returncode == 0`
  and `shutil.which("uv")`. CI has no filter-repo, so it skips there; it runs on the
  maintainer's box via `just test-api-ops`.
- Imports `BASH`, `git`, `init_repo`, `commit` from `script_support`.
- `SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "publish_rewrite.sh"`.

Fixture `source_repo(tmp_path) -> Path`:
- `init_repo(tmp_path / "src")`, then set
  `user.email 1+Fixture@users.noreply.github.com`.
- Commit 1, via env `GIT_AUTHOR_EMAIL`/`GIT_COMMITTER_EMAIL` = `person@private.invalid`:
  `.gitignore` = `.publish-*\n`, `notes.txt` containing `198.51.100.7`, `jar` = `cookie`,
  message `"add notes from 198.51.100.7"`.
- Commit 2: `notes.txt` without the IP, `jar` deleted.
- Commit 3: `README.md`.
- Write `.publish-denylist` (`198.51.100.7` and
  `person@private.invalid==>1+Fixture@users.noreply.github.com`).
- Write `.publish-mailmap` (`Fixture <1+Fixture@users.noreply.github.com> <person@private.invalid>`).

Helper `run_script(src, scratch) -> CompletedProcess[str]`:
- `[BASH, str(SCRIPT), str(scratch)]`, `cwd=src`, `timeout=120`, text output.
- `PATH` gets a `tmp_path/"bin"` directory prepended. It holds an executable `gitleaks`
  stub (`#!/bin/sh\nexit 0\n`, chmod 755).

### Step 5 — Go-public checklist
**Model:** sonnet — content fully specified below; transcribe, keep commands exact
Create `plans/public-release/GO-PUBLIC-CHECKLIST.md`.

**Intro (3 lines):**
- Human-run, one gate at a time.
- Each gate ends with a **Verify** that must pass before the next.
- `/implement-plan` stops before Gate 1.
- Gates 0 and 7 are local. Everything else is outward-facing or touches the family
  instance.
- Never write a denylist value into this file, a commit, an issue or a log.

Placeholders used throughout: `$EVERTOLD_HOME` (NAS), and `NOREPLY` =
`1274287+TheGeneCode@users.noreply.github.com`.

**Gate 0 — Prepare inputs and rewrite (local, no network except tool install)**
1. Make sure everything is committed and pushed to the *old* repo: `git status` clean, on
   `main`, `git fetch && git status -sb` shows no ahead/behind. `EverTold-private` then
   holds the complete pre-rewrite history as the archive. `plans/publish-ready-docs/` must
   be complete. Then
   `git grep -nE '\b(BACKLOG|ENGINEERING-IMPROVEMENTS|FUTURE-IDEAS)\b' -- ':!plans' ':!.claude' ':!.gitignore' ':!backend/tests/test_docs_structure.py' ':!scripts/publish_rewrite.sh'`
   prints nothing.
2. Install the tools: `uv tool install git-filter-repo`. Then `git filter-repo --version`
   and `gitleaks version` both print.
3. Write `.publish-mailmap` (untracked; `.gitignore` covers `.publish-*`):
   - List identities: `git log --all --format='%an <%ae>%n%cn <%ce>' | sort -u`.
   - For every non-bot identity add a line:
     `TheGeneCode <NOREPLY> <that-email>` (maps name and email).
     `TheGeneCode <NOREPLY>` (normalises the name on commits that already use NOREPLY).
   - Leave `dependabot[bot]` and `noreply@github.com` (GitHub web-flow) alone.
4. Choose replacements: `just privacy-scan --history | sed 's/(.*)//' | grep -o 'entry #[0-9]*' | sort | uniq -c`
   lists the entries with history hits (counts only). For each one, append `==>REPLACEMENT`
   in `.publish-denylist`. Use the neutral value phase 1 put in HEAD (for example the NAS
   host became `nas.local`) so old commits read naturally. Entries left without `==>`
   become `***REMOVED***`. Lines apply in file order: put a longer entry before a shorter
   one it contains.
5. `just publish-rewrite`. Expect seven `PASS` lines and exit 0. If anything FAILs:

   | FAIL | Fix |
   |---|---|
   | `idents` | add the missing identity to `.publish-mailmap` |
   | `privacy-scan` content/message hit | add or adjust the denylist line, re-run |
   | `privacy-scan` path or binary-blob hit | stop. It needs a `DROP_PATHS` change in `scripts/publish_rewrite.sh` (commit it, then re-run) or a new plan |
   | `tree` | stop. HEAD changed under a replacement; HEAD must scan clean first (`just privacy-scan`) |
   | `gitleaks` | compare with `just secret-scan` on the source; allowlists are SHA-independent |

6. `just check-fast` in the working repo at that same commit (the `tree` PASS makes this
   proof for the rewritten HEAD).

   **Verify:** all seven PASS;
   `cat ../evertold-publish/source-head` equals `git rev-parse HEAD`; `check-fast` green.

**Gate 1 — Back up and freeze the family instance**
1. On the NAS: `/admin/backups` shows both targets green. Check the status files per
   `docs/ops/BACKUPS.md` § Reading the status files (Litestream and restic both fresh), then take one extra
   on-demand restic snapshot as that doc describes.
2. Note the running commit: `cat "$EVERTOLD_HOME/deploy-status.json"`.
3. Pause the scheduled updater (DSM Task Scheduler entry or crontab line from
   `scripts/nas-install-schedule.sh`) until Gate 8. Nothing rebuilds while remotes move.

   **Verify:** the new snapshot is listed; the schedule is disabled; the app answers
   `/api/health`.

**Gate 2 — Rename the old repo and re-point every clone at it**
1. `gh repo rename EverTold-private -R TheGeneCode/EverTold` (it stays private).
2. Immediately, in every local clone and worktree (`git worktree list`):
   `git remote set-url origin https://github.com/TheGeneCode/EverTold-private.git`.
3. On the NAS: `cd "$EVERTOLD_HOME/repo" && git remote get-url origin`. Set the
   `EverTold-private` URL in the same form (ssh `git@github.com:TheGeneCode/EverTold-private.git`
   or https). The deploy key moves with the renamed repo.
4. Why not rely on GitHub's redirect: it stops the moment Gate 3 reuses the name. Anything
   still pointing at `TheGeneCode/EverTold` would then talk to the *new* repo, and a
   `git push` from an unrewritten clone would publish the old history.

   **Verify:** `git ls-remote origin refs/heads/main` from the working clone and from the
   NAS clone both print the old `main` SHA.

**Gate 3 — Create the new private repo and push the rewrite**
1. `gh repo create TheGeneCode/EverTold --private`. No README, licence or gitignore: it
   must be empty.
2. Re-check the scratch: `cat ../evertold-publish/source-head` still equals the working
   clone's `git rev-parse HEAD`. If not, re-run Gate 0 step 5.
3. Push:
   ```
   cd ../evertold-publish/evertold
   git remote add origin https://github.com/TheGeneCode/EverTold.git
   git push -u origin main
   ```

   **Verify:** `git ls-remote origin` lists only `refs/heads/main` at the rewritten SHA; the
   GitHub commit list shows the noreply identity (avatar linked to the account) on old
   commits.

**Gate 4 — Re-create repo configuration**
1. Secrets: the only `secrets.` reference is `DEPENDABOT_AUTOMERGE_TOKEN`
   (`.github/workflows/dependabot-auto-merge.yml`). Create a fine-grained PAT scoped to
   `TheGeneCode/EverTold` only, with Contents, Pull requests and Workflows read/write. Then:
   - `gh secret set DEPENDABOT_AUTOMERGE_TOKEN -R TheGeneCode/EverTold`
   - `gh secret set DEPENDABOT_AUTOMERGE_TOKEN -R TheGeneCode/EverTold --app dependabot`
   - Revoke the old PAT.
2. Nothing else to carry over:
   - No workflow uses `environment:`.
   - No package is published: `worker-image.yml` builds and tests locally only.
   - Dependabot config is in-tree.

   **Verify:** `gh secret list -R TheGeneCode/EverTold` and `… --app dependabot` both show
   the token.

**Gate 5 — CI green on the new repo**
1. The push already ran `CI` and `Compose smoke`. Start the others:
   `gh workflow run e2e.yml -R TheGeneCode/EverTold` (E2E is schedule/dispatch only) and
   `gh workflow run worker-image.yml -R TheGeneCode/EverTold`.
2. `gh run list -R TheGeneCode/EverTold --limit 10`.

   **Verify:** CI (3 jobs), Compose smoke, E2E (both suites) and Worker image are all green.
   Write down the exact check names shown, for Gate 6's ruleset.

**Gate 6 — Security and repo settings (the ones available while private)**
Apply phase 2's list (phase 6 prompt § Notes from phase 2):
- Code security: dependency graph, Dependabot alerts, Dependabot security updates on.
- Actions → General:
  - Workflow permissions: read repository contents and packages.
  - "Allow GitHub Actions to create and approve pull requests": off.
  - Fork PR workflows from outside collaborators: require approval for all.
  - "Require actions to be pinned to a full-length commit SHA": on if offered.
- Private vulnerability reporting, secret scanning, push protection and rulesets may not be
  offered on a private personal repo. Whatever is not offered moves to **Gate 9b**.
- `gh repo edit TheGeneCode/EverTold --description "Self-hosted family memory journal: elders answer prompts, family reads and asks follow-ups." --homepage "" --add-topic self-hosted --add-topic pwa --add-topic family --add-topic journaling --add-topic fastapi --add-topic sveltekit`.
- Account (github.com/settings/emails): "Keep my email addresses private" and "Block
  command line pushes that expose my email" both on.

  **Verify:**
  `gh api repos/TheGeneCode/EverTold/actions/permissions/workflow` shows
  `"default_workflow_permissions":"read"` and `"can_approve_pull_request_reviews":false`.
  `gh repo view TheGeneCode/EverTold --json description,repositoryTopics` matches.

**Gate 7 — New working clone + full local gate**
1. Close the editor.
2. Rename the old working folder `evertold` → `evertold-private`. Its origin already points
   to `EverTold-private`.
3. Clone the new repo into the same path: `git clone https://github.com/TheGeneCode/EverTold.git evertold`.
4. Copy the untracked local files across: `.env` (dev), `.publish-denylist` (keep it for
   future scans), and the gitignored private tracking docs: `docs/BACKLOG.md`,
   `docs/ENGINEERING-IMPROVEMENTS.md`, `docs/FUTURE-IDEAS.md` and `docs/archive/`. They exist
   only on this disk. Do not copy `.publish-mailmap`.
5. In the new clone:
   - `git config user.name TheGeneCode`
   - `git config user.email NOREPLY`
   - `git config core.hooksPath .githooks`
   - then `cd backend && uv sync`, and `cd frontend && npm ci`.
6. `just privacy-scan --history` → `0 hits` (scans what GitHub actually returned).
7. `just check-full` (~25 min).

   **Verify:** both green.

**Gate 8 — Re-point the family NAS**
1. If the NAS uses ssh: remove its deploy key from `EverTold-private` and add the same
   public half, read-only, to `EverTold` (GitHub allows one repo per deploy key).
2. `cd "$EVERTOLD_HOME/repo" && git remote set-url origin <EverTold URL, same form> && git fetch origin`.
3. Run the updater once by hand (`sudo sh "$EVERTOLD_HOME/repo/scripts/nas-update.sh"`, or
   as set up per `docs/ops/UPDATE.md`). What to expect:
   - It logs "history diverged" and sends that alert (expected).
   - It hard-resets to the new `main`. `reset --hard` leaves the untracked `.env` and
     `data/` alone. **Never run `git clean` here.**
   - The stamp no longer matches, so it rebuilds once. The tree is byte-identical, so this
     is the only rebuild.
   - Do not hand-edit `.deployed_commit` (UPDATE.md § If something goes wrong → Forcing a rebuild).
4. Verify per `docs/ops/UPDATE.md` § By hand steps 4–6: logs, `/api/health` (`wal`,
   `schema_revision` matches), Steward sign-in, open a journal and an entry, run one search.
5. Re-enable the scheduled updater.
6. Optional: `git reflog expire --expire=now --all && git gc --prune=now` in the NAS clone
   to drop old objects.

   **Rollback:** set-url back to `EverTold-private`, move the deploy key back, re-run the
   updater.

   **Verify:** `deploy-status.json` shows `result` ok and the new SHA;
   `git -C "$EVERTOLD_HOME/repo" rev-parse 'HEAD^{tree}'` equals the scratch clone's.

**Gate 9 — Go public**
1. `gh repo edit TheGeneCode/EverTold --visibility public --accept-visibility-change-consequences`.
2. **9b** — apply the rest of phase 2's list right away:
   - Private vulnerability reporting on.
   - Secret scanning on, push protection on.
   - Ruleset on `main`: block force pushes, block deletion, and require the Gate 5 check
     names. That means `Backend (lint + tests)`,
     `Frontend (lint + typecheck + unit + build)`,
     `Secret scan (gitleaks, full history)` and
     `Compose smoke (quickstart + claim round-trip)`.
3. Anonymous check from a temp dir:
   `git clone https://github.com/TheGeneCode/EverTold.git pubcheck`, then
   `just privacy-scan --repo <abs path>/pubcheck --history` from the working clone → 0.
4. Optional: switch the NAS remote to https and delete the deploy key, since a public repo
   needs no credential.

   **Verify:**
   - `gh api repos/TheGeneCode/EverTold --jq .security_and_analysis` shows secret scanning
     and push protection enabled.
   - `gh api repos/TheGeneCode/EverTold/private-vulnerability-reporting` → `{"enabled":true}`.
   - `gh api repos/TheGeneCode/EverTold/secret-scanning/alerts --jq length` → `0`.
   - `gh repo view TheGeneCode/EverTold-private --json visibility` → `PRIVATE`.

**Gate 10 — v1.0.0**
1. Branch `release/1.0.0` in the new clone. In the same PR:
   - `CHANGELOG.md`: change `## [1.0.0] - unreleased` to `## [1.0.0] - YYYY-MM-DD` and
     delete the `<!-- dated and tagged in public-release phase 6 -->` line.
   - `docs/QUICKSTART.md` § Tested runs: add a CI row and a row for a run from the fresh
     public clone.
   - Mark phase 6 ✓ in `plans/public-release/README.md`.
   - `git mv plans/public-release plans/complete/public-release` and
     `git mv plans/publish-evertold-rewrite-history.md plans/complete/public-release/`, and
     `git mv plans/publish-ready-docs plans/complete/public-release/` if it is still in
     `plans/`.
   - Then `just check-fast`, open the PR, wait for green, merge.
2. On the merged `main`: `git tag -a v1.0.0 -m "Evertold 1.0.0" && git push origin v1.0.0`.
3. Release notes:
   `awk '/^## \[1\.0\.0\]/{f=1;next} /^## \[/{f=0} /^\[[^]]*\]: /{next} f' CHANGELOG.md > ../release-notes.md`,
   then
   `gh release create v1.0.0 -R TheGeneCode/EverTold --title "Evertold 1.0.0" --notes-file ../release-notes.md`.

   **Verify:** `gh release view v1.0.0 -R TheGeneCode/EverTold`; the README CI badge is
   green; the About screen links to the public repo.

**Gate 11 — Image publishing decision**
Recommended: publish the app image to `ghcr.io/thegenecode/evertold` on `v*` tags, so
strangers need not build. That is its own small plan (`/plan-feature publish the app image
to GHCR on release tags`). If deferred, open an `enhancement` issue on the public repo
instead, so strangers can see it is planned.

**Gate 12 — Tidy up**
1. Archive `EverTold-private` (Settings → Archive): it is read-only, stays private, and
   stops Dependabot PRs. Keep it; it is the pre-rewrite record.
2. Re-clone (or `set-url`) any other machine's clone, and update any script or scheduled
   task that names the old folder.
3. genekit: grep its ledger and notes for the old repo name and fix per its
   `CHARTER.md` § Ledger hygiene.
4. Delete `../evertold-publish/` and `.publish-mailmap`. Both hold private strings.

   **Verify:** `gh repo view TheGeneCode/EverTold-private --json isArchived` → `true`;
   the scratch folder is gone.

### Step 6 — Dry run against current HEAD, then stop
**Model:** sonnet — runs local commands and reports; no judgment beyond reading output
1. If `git filter-repo --version` fails, ask the user to approve
   `uv tool install git-filter-repo` (network, writes outside the repo).
2. If `.publish-mailmap` is missing, stop and tell the user to do Gate 0 steps 3–4 first.
   Never create or read its values yourself, and never print denylist lines.
3. Run `just publish-rewrite`. The working tree carries this plan's uncommitted changes, so
   expect the "uncommitted changes" warning; the run tests the committed HEAD. Report each
   `PASS`/`FAIL` line and the commit counts.
4. A FAIL caused by missing replacements or mailmap lines is an input problem for the human,
   not a code fix. Report the failing check name and the per-kind counts only.
5. Stop and report. Gate 1 onward is the human's, and the final Gate 0 run happens after
   these changes are committed.

## Tests
`backend/tests/test_privacy_scan.py` (pure cells first, no `client`/`db_session`):

| Test | Setup | Expected |
|---|---|---|
| `test_replace_text_literal_becomes_case_insensitive_regex` | `to_replace_text("198.51.100.7\n")` | `"regex:(?i)198\\.51\\.100\\.7\n"` |
| `test_replace_text_keeps_and_escapes_literal_replacement` | `literal:a\b==>x\y` | line ends `==>x\\y`; body `regex:(?i)a\\\\b` |
| `test_replace_text_passes_regex_entry_through` | `regex:host-\d+==>host-N` | identical line |
| `test_replace_text_drops_comments_and_blanks` | `# c\n\n  zz-private-sibling  \n` | exactly one line, stripped |
| `test_replace_text_rejects_invalid_entry_by_line_number` | `ab` on line 2 | `DenylistError` naming `#2`, message lacks `ab` |
| `test_replace_text_removes_everything_the_scanner_finds` | denylist `[IP, "literal:" + EMAIL + "==>1+F@users.noreply.github.com", "regex:host-\\d+"]`; sample `"see 198.51.100.7, PERSON@PRIVATE.INVALID and host-12"`; apply each emitted line filter-repo-style (`rsplit("==>",1)`, strip `regex:`, `re.compile(bytes).sub(repl_bytes, data)`, default `b"***REMOVED***"`) | `scan_source` on the result returns `[]`; the noreply replacement is present |
| `test_emit_replace_text_writes_lf_file` | CLI `--denylist <tmp> --emit-replace-text <tmp>/out.txt` | exit 0; `b"\r" not in out.read_bytes()`; stdout has the count and no denylist value |
| `test_emit_replace_text_without_denylist_is_error` | `--denylist missing --emit-replace-text out` | exit 2; `out` not created |
| `test_emit_replace_text_excludes_other_modes` | `--history --emit-replace-text x` | `SystemExit` (argparse) |

`backend/tests/test_publish_rewrite.py` (`ops`, skipped without filter-repo; fixture `source_repo` above):

| Test | Setup | Expected |
|---|---|---|
| `test_rewrite_scrubs_history_and_keeps_head_tree` | `run_script(source_repo, tmp_path/"scratch")` | rc 0; stdout has `PASS tree`, `PASS privacy-scan`, `PASS idents`. In `scratch/evertold`: `git log --all -p --format=%B%n%ae%n%ce` contains neither `198.51.100.7` nor `person@private.invalid`; `jar` absent from `git log --all --name-only`. The source repo's HEAD SHA is unchanged and its history still contains `person@private.invalid` (source untouched) |
| `test_residual_path_hit_fails_without_printing_value` | add a commit creating then a commit deleting `zz-private-sibling.md`; add `zz-private-sibling` to the denylist | rc 1; `FAIL privacy-scan`; `zz-private-sibling` appears in neither stdout nor stderr |
| `test_missing_mailmap_exits_2_and_creates_nothing` | delete `.publish-mailmap` | rc 2; scratch dir does not exist |
| `test_refuses_to_delete_unmarked_scratch_dir` | pre-create scratch with `keep.txt` | rc 2; `keep.txt` still present |
| `test_rerun_replaces_its_own_scratch_dir` | run twice | both rc 0 |

## Verification
- `just check-fast` — lint + unit tests, both stacks (covers Step 1's pure tests and the
  Step 2 refactor).
- `just test-api-ops` — required, since the change touches `scripts/`. It runs
  `test_publish_rewrite.py` and `test_nas_scripts_functional.py` (Step 2 import change).
- `just privacy-scan` → `0 hits` on tracked files. Then
  `just privacy-scan --message-file plans/public-release/GO-PUBLIC-CHECKLIST.md` and
  `just privacy-scan --message-file plans/publish-evertold-rewrite-history.md` → `0 hits`.
  These new files will be published.
- `just secret-scan` → no leaks.
- `bash -n scripts/publish_rewrite.sh` → exit 0.
- Smoke (Step 6): `just publish-rewrite` → creates `../evertold-publish/evertold` and
  prints seven `PASS` lines plus `commits: N -> M`; exit 0; the source repo's `git status`
  and `git rev-parse HEAD` are unchanged. With the human's real inputs a FAIL is possible,
  and that is reported, not fixed in code. The run then **stops**: Gates 1–12 of
  `plans/public-release/GO-PUBLIC-CHECKLIST.md` are human-run, one at a time.
