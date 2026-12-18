# Strategy: Ops docs for any host, and a quickstart proven on a clean machine
**Verify:** `just check-fast`
**Queue:** not fit (phase 2 ends with a Docker clean-clone run and a human phone check, and lint + unit tests cannot judge whether a runbook reads clearly to a stranger); run each phase with /implement-plan

Source prompt: `plans/public-release/phase-05-ops-docs-accuracy.md` (findings F3, F11 in
`plans/public-release/README.md`).

## Overview

`docs/ops/*.md` is written for one Synology NAS and its author: `/volume1/...` paths, a Windows
desktop running `rest-server`, a PowerShell push-to-NAS flow presented as the update route, and
`just` assumed everywhere. The README's quickstart has never been run from a clean clone. This
strategy (1) adds a test that every command, script flag, repo path and env var named in the
docs really exists, (2) writes a two-track quickstart (track 1 *Try it locally* in a new
`docs/QUICKSTART.md`; track 2 *Run it for your family* = `docs/ops/DEPLOY.md`) and proves track
1 with a new `scripts/quickstart-smoke.sh` that follows the doc literally, in CI and on the dev
box, (3) generalises DEPLOY + UPDATE to `$EVERTOLD_HOME` with Synology as a labelled example and
the PowerShell tooling in an "Optional: push-to-NAS helper scripts" section, and (4) does the
same for the remaining runbooks and guards it. Phased for session size: ~10 docs, two scripts,
one CI workflow and four test files will not fit one `/implement-plan` run.

## Stack Decisions

| Concern | Choice | Why |
|---|---|---|
| Where track 1 lives | New `docs/QUICKSTART.md`; track 2 is `docs/ops/DEPLOY.md` | DEPLOY.md is already the production runbook; putting a plain-HTTP trial inside it would mix "never do this on the internet" settings into the production page. One page per track, each linked from the README. |
| How the quickstart is proven | `scripts/quickstart-smoke.sh` reads the env edits from a marked block in `QUICKSTART.md` and the password-reset command from `docs/USER-GUIDE.md`, then runs the doc's commands in a copy of the working tree (no `.env`, no `data/`) | A smoke that hard-codes its own copy of the steps proves the script, not the doc. Reading the doc means a doc edit that breaks the trial breaks CI. |
| CI for compose | New `.github/workflows/compose-smoke.yml`, unfiltered (every PR + push to `main`) | `worker-image.yml` is the precedent for a Docker job. Path filters would have to list nearly the whole tree (Dockerfile, backend, frontend, compose, `.env.example`, the docs the smoke reads), so a filter buys little and risks a gap. |
| `$EVERTOLD_HOME` | Doc variable for the folder holding the deploy clone (`$EVERTOLD_HOME/repo`), logs and status files; examples use `/opt/evertold`; Synology example `/volume1/docker/evertold` | Matches the layout the scripts already assume, so the maintainer's NAS needs no move. |
| Updater scripts on other hosts | `scripts/nas-update.sh` and `scripts/nas-install-schedule.sh` derive their default paths from their own location instead of `/volume1/...`; names unchanged | Renaming breaks the maintainer's installed crontab entry. Self-locating defaults resolve to the identical paths on the NAS, and to the right paths anywhere else. |
| Script-only env vars (`REPO_DIR`, `DEPLOY_ALERT_URL`, `EVERTOLD_HOME`, …) | The accuracy guard accepts any variable a script reads as `NAME="${NAME:-…}"`; they stay out of `docs/CONFIGURATION.md` | CONFIGURATION.md is the app + compose contract, and `test_config_docs.py` rejects names no app/compose source knows. Deliberate deviation from the prompt's "every env var is in CONFIGURATION.md": the script header is their documentation. |
| Non-tunnel ingress (Caddy/nginx, Tailscale) | Docs only: one paragraph + HARDENING.md's settings table, an honest note that the shipped production file assumes the tunnel (backups included), and a FUTURE-IDEAS item for a proxy-shaped compose file | Decided with the user in planning. `docker-compose.prod.yml` forces `EVERTOLD_TRUSTED_PROXY=cloudflare`, requires the token, and is the only file with the backup sidecars; reshaping it is a separate piece of work. A missing capability goes in `docs/FUTURE-IDEAS.md`, not BACKLOG (that file's own rule). |

## Architecture Overview

```
docs/
  QUICKSTART.md                 NEW  track 1, env marker block, tested-runs table
  README.md                          index: QUICKSTART first under "Running it"
  USER-GUIDE.md                      password-reset block (read by the smoke)
  FUTURE-IDEAS.md                    +#25 proxy-shaped compose, +#26 NAS app templates
  ops/
    DEPLOY.md                        track 2, $EVERTOLD_HOME, alternatives, Synology example
    UPDATE.md                        by hand / scheduled / optional helper scripts
    BACKUPS.md RESTORE-DRILL.md CHECKPOINTS.md TRANSCRIPTION.md VPS-MIGRATION.md
README.md                            Quickstart section mirrors QUICKSTART's env block
.env.example                         backup defaults + helper block relabelled (phase 4)
scripts/
  lib/smoke.sh                  NEW  shared health/WAL/claim-round-trip helpers
  compose-smoke.sh                   sources lib/smoke.sh
  quickstart-smoke.sh           NEW  follows QUICKSTART.md literally
  nas-update.sh                      self-locating defaults
  nas-install-schedule.sh            self-locating SCRIPT/LOG
justfile                             + quickstart-smoke; check-ops runs it
.github/workflows/
  compose-smoke.yml             NEW  just smoke && just quickstart-smoke
  dependabot-auto-merge.yml          workflows: [CI, Worker image, Compose smoke]
backend/tests/
  repo_docs.py                  NEW  shared helpers: justfile recipes, config names, code spans, headings
  test_ops_docs_accuracy.py     NEW  commands / flags / paths / env vars / runbook headers / Synology sections
  test_quickstart_docs.py       NEW  doc ↔ smoke ↔ README consistency
  test_ci_workflow.py                + compose-smoke workflow test; imports from repo_docs
  test_config_docs.py                imports from repo_docs
  test_nas_scripts_functional.py     + self-locating default tests
```

## Infrastructure to Reuse

| Source | What to reuse |
|---|---|
| `backend/tests/test_ci_workflow.py:37,83` | `_RECIPE` regex and `_justfile_recipes()` — moved to `repo_docs.py`, not copied |
| `backend/tests/test_config_docs.py:12-38` | `documented_list()` / `documented()` and their regexes — moved to `repo_docs.py` |
| `scripts/check_links.py` | `_FENCE_RE`, `_INLINE_CODE_RE`, `_HEADING_RE` patterns (re-derive in `repo_docs.py`; the checker itself stays standalone) |
| `scripts/compose-smoke.sh` | health wait, WAL assert, claim round-trip — extracted to `scripts/lib/smoke.sh` |
| `.github/workflows/worker-image.yml` | Docker CI job shape, pinned `actions/checkout` and `extractions/setup-just` SHAs |
| `docs/ops/HARDENING.md#deployment-shapes` | The settings table each ingress needs — linked, never restated |
| `backend/tests/test_nas_scripts_functional.py` | `$BASH_ENV` stubbing and `_posix()` path handling for the updater tests |

## Phase Breakdown

| Phase | Plan file | Name | Deliverable | Depends on |
|---|---|---|---|---|
| 1 | `ops-docs-any-host-phase-01.md` | Docs accuracy guard | `repo_docs.py` + `test_ops_docs_accuracy.py` (recipes, script flags, repo paths, env vars) green over ops docs, README, USER-GUIDE | — |
| 2 | `ops-docs-any-host-phase-02.md` | Quickstart, proven | `docs/QUICKSTART.md`, `scripts/quickstart-smoke.sh`, `scripts/lib/smoke.sh`, compose-smoke CI workflow, clean-clone run recorded (incl. phone + password reset) | 1 |
| 3 | `ops-docs-any-host-phase-03.md` | DEPLOY + UPDATE for any host | Track 2 in DEPLOY.md, UPDATE.md restructured, helper-scripts section, self-locating updater scripts, runbook-header guard | 2 |
| 4 | `ops-docs-any-host-phase-04.md` | Remaining runbooks + Synology guard | BACKUPS / RESTORE-DRILL / CHECKPOINTS / TRANSCRIPTION / VPS-MIGRATION generalised, `.env.example` placeholders, Synology-section guard, FUTURE-IDEAS items, phase-6 notes | 3 |

## Deferred / Out of Scope for v1

- A proxy-shaped production compose file (backups without the tunnel) — FUTURE-IDEAS #25 (phase 4).
- Unraid / TrueNAS app templates and other one-click installers — FUTURE-IDEAS #26 (phase 4).
- Kubernetes / Helm; publishing images (phase 6 of the release decides).
- Renaming `nas-*.sh` to host-neutral names (would break the installed crontab entry).

## End-to-End Verification

1. `just check-fast` green (includes `test_ops_docs_accuracy.py`, `test_quickstart_docs.py`).
2. `just test-api-ops` green (updater scripts, compose).
3. `just lint-docs` green (links, anchors).
4. `just quickstart-smoke` passes on the dev box (Docker Desktop) and the `Compose smoke` workflow
   passes on a PR.
5. `docs/QUICKSTART.md` § Tested runs has a row for the manual clean-clone walk-through,
   including the phone claim and the User Guide's password-reset command.
6. `grep -rn '/volume[0-9]' docs/ops docs/QUICKSTART.md` hits only lines under a heading that
   says "Synology" or "helper scripts" (the phase-4 guard enforces this).
