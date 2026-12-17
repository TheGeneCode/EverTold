# Strategy: Privacy scrub of the working tree (public-release phase 1)
**Verify:** `just check-fast`

## Overview
Release phase 1 of `plans/public-release/README.md` (findings F2–F7): make HEAD safe to publish
— no personal data, no infrastructure identifiers, no private repo names — and add guards that
keep it that way. History is release phase 6's job; this feature only fixes what HEAD ships, so
phase 6's `git filter-repo` rewrite has less to scrub and its verification (`just privacy-scan
--history`, `gitleaks git`) reuses the tools built here. Three phases: build the local denylist
scanner first (so every later edit is measurable), scrub HEAD to 0 hits second, and only then
switch on the commit hooks + CI gate (turning them on earlier would block the scrub's own
commits). Each phase fits one `/implement-plan` session.

**Rule for every phase: never write a private value into a tracked file** — plans, tests,
comments, commit messages and examples included. Refer to values by description ("the LAN IP
default", "the sibling repo name"). Literal values live only in the untracked
`.publish-denylist`, which agents must never `cat`/Read (its contents would land in the
transcript) — they only run the scanner, whose output is masked.

## Stack Decisions
| Concern | Choice | Why |
|---|---|---|
| Scanner runtime | `scripts/privacy_scan.py`, stdlib only, run via `uv run --no-project --python 3.13 python …` | No backend deps needed; `uv` avoids the Windows `python3` Store-stub trap; runs identically from a hook in a fresh clone |
| Denylist syntax | `literal` (case-insensitive) / `regex:PATTERN` / optional `==>REPLACEMENT` suffix (ignored by scanner) | A subset of `git filter-repo --replace-text` syntax, so phase 6 can use the same file |
| Denylist in CI | None — CI runs gitleaks only; scanner prints `SKIPPED` and exits 0 with no denylist | Committing the denylist would publish exactly what it guards |
| NAS host/user after removing defaults | Process env → repo-root `.env` → clear error (shared `scripts/lib/NasConfig.ps1`) | Human's choice; makes `.env.example`'s existing claim ("read by scripts/nas-deploy.ps1") true |
| SSH port default | `22` (was a non-standard port) | Standard default for strangers; the human sets theirs in `.env` |
| Vendored sibling toolkit `ops/nas-canonical/` | **Delete** + drift test + `nas-drift-accept` recipe | Its 4-commit history shows only snapshot refreshes ("neither upstream change needs porting") — it never caught a change worth porting, and every file names the private sibling repo |
| Internal folders (F7) | Keep `plans/`, `docs/plan-notes.md`, `docs/RESEARCH.md`, `docs/UX-AUDIT.md`, `.claude/CLAUDE.md`; scrub identifiers | Honest build log + contributor AI guide; the only systematic identifier in `plans/` is absolute Windows user paths (57 files), mechanically fixable |
| Author's first name | **Not** private (human's decision: the GitHub handle already contains it) — no denylist entry, UX-AUDIT sign-offs stay | — |
| Hooks | One hook dir: `just install-hooks` sets `core.hooksPath=.githooks`; `.githooks/pre-commit` = formatter + gitleaks (warn if missing) + denylist scan; `.githooks/commit-msg` = denylist scan | Human's choice; also fixes the dead formatter hook (`.git/hooks` copy is ignored once `core.hooksPath` is set) |
| Gitleaks in CI | New `secrets` job in `ci.yml` (not `audit.yml`, which is weekly), checksum-pinned release binary, runs `just secret-scan` over full history | `gitleaks-action` would bypass `just` (breaks the CI/local parity `test_ci_workflow.py` enforces) and needs a licence key for org repos |

## Architecture Overview
```
.gitignore                         + .publish-* (denylist, phase-6 mailmap/replace files)
.publish-denylist                  untracked, human-filled (template written in phase 01)
.gitleaks.toml                     NEW (phase 03) extend defaults + 2 path+line allowlists
.githooks/pre-commit               REWRITTEN (phase 03) formatter → gitleaks → privacy scan
.githooks/commit-msg               NEW (phase 03) privacy scan of the message
.github/workflows/ci.yml           + secrets job (phase 03)
justfile                           + privacy-scan (01), - nas-drift-accept (02),
                                   + secret-scan, install-hooks → core.hooksPath (03)
scripts/privacy_scan.py            NEW (phase 01)
scripts/lib/NasConfig.ps1          NEW (phase 02) Read-DotenvFile, Resolve-NasSetting
scripts/nas-deploy.ps1             no literal host/user defaults (02)
scripts/nas-checkpoint.ps1         〃
scripts/sync-env-to-nas.ps1        〃
scripts/pre-commit                 RENAMED → scripts/format-staged.sh (03)
ops/nas-canonical/                 DELETED (02)
backend/tests/test_privacy_scan.py NEW (01)
backend/tests/test_git_hooks.py    NEW (03, ops)
backend/tests/test_nas_canonical_drift.py  DELETED (02)
```

## Infrastructure to Reuse
| Source | What to reuse |
|---|---|
| `scripts/nas-checkpoint.ps1` `Get-LocalDataOverride` (lines ~82-100) | Existing `.env` line parser — moves into `scripts/lib/NasConfig.ps1` |
| `scripts/sync-env-to-nas.ps1` lines ~53-59 | Second copy of the same parser — replaced by `Read-DotenvFile` |
| `backend/tests/test_nas_checkpoint_script.py` `_run_nas_checkpoint` + fake-bin harness | Functional PowerShell tests with a fake `ssh` on PATH |
| `backend/tests/test_pytest_markers.py` `_OPS_MODULES` / `_NOT_OPS_BY_DESIGN` | Every new subprocess-using test module must be classified here |
| `backend/tests/test_ci_workflow.py` `test_ci_workflow_runs_the_local_gate` | Pinned recipe set for `ci.yml` — gains `secret-scan` |
| `.githooks/pre-commit` (gitleaks `--pre-commit --staged --redact`) | Existing staged secret scan — kept, softened to warn when gitleaks is absent |
| genekit | Nothing applicable (no denylist/secret-scan module); scanner is repo-specific ops tooling |

## Phase Breakdown
| Phase | Plan file | Name | Deliverable | Depends on |
|---|---|---|---|---|
| 1 | `privacy-scrub-tree-phase-01.md` | Denylist scanner | `scripts/privacy_scan.py` + tests, `just privacy-scan`, `.publish-*` ignored, human-seeded denylist, baseline hit report | — |
| 2 | `privacy-scrub-tree-phase-02.md` | Scrub HEAD | NAS scripts without literal defaults (`.env` fallback), `.env.example` placeholders, `ops/nas-canonical/` removed, plans/docs scrubbed; `just privacy-scan` = 0 | 1 |
| 3 | `privacy-scrub-tree-phase-03.md` | Guards on | `.gitleaks.toml`, `just secret-scan`, CI `secrets` job, consolidated hooks, docs, release notes for phases 2 and 6 | 2 |

## Deferred / Out of Scope for v1
- History rewrite, new repo, cookie-jar removal from history — release phase 6.
- Doc prose rewrites (ops runbooks for strangers, README restructure) — release phases 4–5;
  this feature only fixes factual claims it invalidates.
- App security pass — release phase 2.
- **Human follow-ups outside this repo:** (a) the personal `/plan-feature` skill writes absolute
  `C:\Users\…` paths into plans — with the OS user name denylisted, the new pre-commit hook will
  block such plan files; switch the skill to repo-relative paths. (b) Consider adding
  `.publish-denylist` to the user-level Claude read-deny rules so no agent can print it.

## End-to-End Verification
1. `just check-fast` and `just test-api-ops` green.
2. `just privacy-scan` → `0 hits` on HEAD (with the human's filled denylist).
3. `just privacy-scan --denylist does-not-exist` → `SKIPPED`, exit 0.
4. `just secret-scan` → gitleaks reports no leaks (4 historical fixture hits allowlisted).
5. `just privacy-scan --history` runs to completion and reports history-only hits (expected;
   phase 6 clears them) — record counts by kind, never values.
6. `git config core.hooksPath` → `.githooks`; running `.githooks/pre-commit` with nothing staged
   exits 0.

## Dropped from HEAD
Removed in phase 2 of the privacy scrub; release phase 6 must expect them absent from rewritten HEAD:
- `ops/nas-canonical/`
- `backend/tests/test_nas_canonical_drift.py`
