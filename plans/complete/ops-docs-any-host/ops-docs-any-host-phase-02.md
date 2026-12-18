## Phase Context
Phase 2 of 4. Phase 1 added `backend/tests/repo_docs.py` and `backend/tests/test_ops_docs_accuracy.py`
(recipes, script flags, repo paths and env vars named in docs must exist). This phase writes
track 1 of the quickstart (`docs/QUICKSTART.md`), a smoke script that follows it literally, a CI
workflow that runs it, and the recorded clean-clone run. Strategy:
`plans/ops-docs-any-host/strategy-ops-docs-any-host.md`.
Run after `ops-docs-any-host-phase-01.md` is complete and green. Sized for one `/implement-plan`
session; if interrupted, re-run `/implement-plan <this file>` — it resumes from its checkpoint.

# Plan: A quickstart proven from a clean clone

## Context
The README's quickstart (clone, `.env` edit, `docker compose up`, grep the setup code) has never
been run from scratch, and `scripts/compose-smoke.sh` — the only compose test — uses the
`EVERTOLD_DEV_SEED` back door instead of the setup code, is not in CI, and never runs the
User Guide's Docker password-reset command. A stranger's first ten minutes decide whether
they trust the project; this phase makes those ten minutes tested.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Health wait, WAL assert, claim round-trip (to extract) | `scripts/compose-smoke.sh:43-150` |
| Setup-code log line `Evertold is not set up yet. Setup code: %s — enter it on the /setup page.` and code format | `backend/src/evertold/auth/setup_code.py:56-66`, `backend/src/evertold/config.py:21` `normalise_setup_code` |
| First-Steward endpoint `POST /api/auth/bootstrap` body `{setup_code, display_name, password (≥12), email?}` → 200 + `evertold_session` cookie | `backend/src/evertold/api/auth.py:125`, `backend/src/evertold/api/schemas/auth.py:18` `BootstrapIn` |
| Login `POST /api/auth/login` body `{display_name, password}` | `backend/src/evertold/api/schemas/auth.py:27` `LoginIn` |
| Journaler + claim-link admin calls | `scripts/compose-smoke.sh` (`/api/admin/people/journaler`, `/api/admin/people/{id}/links` `{"purpose":"claim"}`) |
| Password-reset command the smoke must run verbatim | `docs/USER-GUIDE.md` § "Locked out of the Steward account" (`docker compose exec -u evertold app python -c "…"` block, placeholders `Sam`, `YOUR_NEW_PASSWORD`) |
| Dev port binding + phone-on-LAN switch | `docker-compose.override.yml` (`${EVERTOLD_DEV_BIND:-127.0.0.1}:8081:8000`) |
| Plain-HTTP LAN settings row | `docs/ops/HARDENING.md#deployment-shapes` |
| Docker CI job shape and pinned action SHAs | `.github/workflows/worker-image.yml` (`actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1`, `extractions/setup-just@53165ef7e734c5c07cb06b3c8e7b647c5aa16db3 # v4`) |
| Auto-merge must list every PR workflow | `.github/workflows/dependabot-auto-merge.yml:20`, enforced by `backend/tests/test_ci_workflow.py::test_dependabot_auto_merge_waits_on_every_pull_request_workflow` |
| Recipe-invocation parser for the new workflow test | `backend/tests/test_ci_workflow.py` `_invoked_recipes()` |
| README budget | `backend/tests/test_docs_structure.py` (README ≤ 14 000 bytes; every `docs/**/*.md` linked from `docs/README.md`) |

## Approach
Track 1 goes in a new `docs/QUICKSTART.md`; track 2 stays `docs/ops/DEPLOY.md` (rewritten in
phase 3) — one page per track so plain-HTTP trial settings never sit inside the production
runbook. The smoke proves the **doc**, not itself: it copies the working tree the way a clone
would see it (tracked + untracked-not-ignored files, so never `.env` or `data/`), applies the
env lines it reads from a marked block in `QUICKSTART.md`, runs the doc's own commands, and runs
the reset command it extracts from `USER-GUIDE.md`. Shared logic with `compose-smoke.sh` moves
to `scripts/lib/smoke.sh`. A new unfiltered `Compose smoke` workflow runs both smokes; the
second build reuses the first's layer cache. Rejected: making `compose-smoke.sh` do both (it
must keep working in-place on the NAS for `just check-ops`, with its dev-seed shortcut).

## Implementation Steps
**Model profile:** 1 opus · 5 sonnet · 0 haiku

### Step 1 — `scripts/lib/smoke.sh` (new) and refactor `scripts/compose-smoke.sh` onto it
**Model:** sonnet — extraction with an existing script as the spec.

New `scripts/lib/smoke.sh` (LF, sourced, no shebang execution, no `set -e` of its own; header
comment says it is sourced by `compose-smoke.sh` and `quickstart-smoke.sh`). Functions, each
printing `SMOKE FAIL: …` to stderr and `return 1` on failure:
- `smoke_wait_healthy <base_url>` — the 30×2 s `curl -fsS <base>/api/health` loop; echoes the body
  on success.
- `smoke_assert_wal <health_body>` — the `"journal_mode":"wal"` grep.
- `smoke_claim_roundtrip <base_url> <steward_cookie> <scratch_dir> [expected_url_prefix]` —
  the journaler → claim link → fresh-jar claim → `HttpOnly`/`SameSite=Lax` → `/api/auth/me` →
  re-claim-is-400 sequence, verbatim from `compose-smoke.sh`. `<steward_cookie>` is passed to
  `curl -b` unchanged (curl accepts both `name=value` and a jar path). When
  `expected_url_prefix` is given, also assert the claim URL starts with it.
- `smoke_dump_logs <compose cmd…>` — `"$@" logs --tail 200 app` to stderr, `|| true`.
`compose-smoke.sh`: `. "$(dirname "$0")/lib/smoke.sh"`, replace the inline blocks with the calls,
call `smoke_dump_logs "${COMPOSE[@]}"` from `cleanup` when the exit status is non-zero. Update its
header ("run on the NAS or any Docker host" — drop "not the Windows dev box": Docker Desktop
runs it). Behaviour and output (`SMOKE OK`) unchanged.

### Step 2 — `docs/QUICKSTART.md` (new), README section, docs index
**Model:** sonnet — prose to a fixed outline; the markers and commands are contracts the smoke reads.

`docs/QUICKSTART.md` outline (headings as written; plain language, short sentences — the
reader may be a family member, not a developer):

```
# Try Evertold on your own computer
**Who this is for:** anyone deciding whether Evertold suits their family. Nothing leaves your computer.
**You need:** Git, and Docker with Compose v2 (Docker Desktop on Windows/macOS, Docker Engine on Linux). About 2 GB of disk.
**Time:** about 15 minutes; the first build takes several of them.

> Everything you type in this trial lives in one file, `data/evertold.db`, in this folder. That is
> fine for trying it. Before your family writes real memories, set up the real install
> (ops/DEPLOY.md) **and its [backups](ops/BACKUPS.md)** — before you invite anyone.

## 1. Get the code         git clone <same URL as README> evertold && cd evertold
## 2. Make your settings file
   cp .env.example .env   (PowerShell: Copy-Item .env.example .env)
   "Open .env in a text editor and change these two lines:"
   <!-- quickstart-env:start -->
   ```env
   EVERTOLD_COOKIE_SECURE=0
   EVERTOLD_PUBLIC_BASE_URL=http://localhost:8081
   ```
   <!-- quickstart-env:end -->
   Why each (reuse README's current wording: plain http drops Secure cookies; links you hand out
   point at this computer). Never use EVERTOLD_COOKIE_SECURE=0 on a server reached over the internet.
## 3. Start it             docker compose up -d --build
## 4. Find your setup code docker compose logs app | grep -i "setup code"
                           (PowerShell: docker compose logs app | Select-String "setup code")
   Quote the line it prints; say it repeats at each start until a Steward exists.
## 5. Become the Steward   open http://localhost:8081, enter the code, your name, a password of 12+ characters.
## 6. Add a Journaler and open their link
   The Steward screens' exact button names — copy them from docs/USER-GUIDE.md's Steward section,
   do not paraphrase. Open the claim link in a private window to see what the Journaler sees.
## 7. Optional: try it from a phone on the same Wi-Fi
   In .env: EVERTOLD_DEV_BIND=0.0.0.0 and EVERTOLD_PUBLIC_BASE_URL=http://<this computer's LAN address>:8081
   (how to find the LAN address on Windows/macOS/Linux, one line each); docker compose up -d;
   issue a NEW claim link (old links carry the old address); allow port 8081 through the
   computer's firewall if the phone cannot connect. Leave EVERTOLD_TRUSTED_PROXY=off.
## What does not work in this trial, and why
   - No "install as an app" and no offline mode on the phone: browsers only run the offline
     helper (service worker) on https, or on the same computer at localhost.
   - No email: no mail server is set, so hand out links yourself (QR code / copy). Email is set up in DEPLOY.md.
   - Sign-in cookies cross your Wi-Fi unencrypted: trusted home networks only.
   - Reachable only at home; nothing is backed up automatically (backups come with the real install).
   (Add any further limit the Step 6 run actually hits.)
## Stop, restart, or start over
   docker compose down / docker compose up -d. Start over = stop, then delete the data folder
   (Linux: the files belong to the container's user, so `sudo rm -rf data`). Say plainly this
   deletes every trial memory.
## Next: run it for your family     → ops/DEPLOY.md (one sentence on what it adds: a domain, a tunnel, email, backups)
## Troubleshooting                  table: port 8081 busy; no setup-code line (a Steward already exists, or the app is still starting); signed out right after signing in (the COOKIE_SECURE edit was missed); phone cannot connect (DEV_BIND/firewall)
## Tested runs
   | Date | OS | Docker | How | Result |   (Step 6 fills it)
```

Then:
- `README.md` § "Quickstart (try it on your computer)": keep the clone / `cp` / `up` / grep
  lines, replace the `# Edit .env: …` comment with a separate ```` ```env ```` block holding the
  identical two lines, keep the backups sentence, and link "step-by-step, including a phone
  and what does not work: ``[docs/QUICKSTART.md](docs/QUICKSTART.md)``". Stay ≤ 14 000 bytes.
- `docs/README.md` § "Running it": add a first bullet linking QUICKSTART.md: "try it on your own
  computer in 15 minutes".
- `backend/tests/test_ops_docs_accuracy.py`: append `REPO_ROOT / "docs" / "QUICKSTART.md"` to
  `SCANNED`.

### Step 3 — `scripts/quickstart-smoke.sh` (new)
**Model:** opus — several silent-failure traps (copy that leaks `.env`, project-name collision with a dev stack, root-owned `data/`, no TTY in CI, doc extraction that matches nothing).

Write `scripts/quickstart-smoke.sh` (`#!/usr/bin/env bash`, `set -euo pipefail`, LF — `.gitattributes`
already forces `*.sh` to LF). It must run under Git Bash on Windows (Docker Desktop) and on
`ubuntu-latest`. Header comment: what it proves ("a stranger following docs/QUICKSTART.md from a
fresh clone reaches a working Steward, a claimed Journaler and a working password reset"), that
it reads the doc rather than duplicating it, and that it tests the **working tree** (commit not
required).

Sequence:
1. `ROOT="$(cd "$(dirname "$0")/.." && pwd)"`; `. "$ROOT/scripts/lib/smoke.sh"`.
   `QS="$ROOT/docs/QUICKSTART.md"`, `UG="$ROOT/docs/USER-GUIDE.md"`, `BASE=http://localhost:8081`.
2. Preflight: if `curl -fsS -o /dev/null "$BASE/api/health"` succeeds, fail with
   `SMOKE FAIL: something already answers on port 8081 — stop your dev stack (docker compose down) first`.
3. `SCRATCH="$(mktemp -d "${TMPDIR:-/tmp}/evertold-quickstart.XXXXXX")"`; `WORK="$SCRATCH/evertold"`.
   Copy the clone-equivalent tree: `(cd "$ROOT" && git ls-files -co --exclude-standard -z | tar --null --ignore-failed-read -T - -cf -) | (mkdir -p "$WORK" && cd "$WORK" && tar -xf -)`
   (GNU tar: Git Bash's `/usr/bin/tar`; `--ignore-failed-read` tolerates a tracked file deleted
   in the working tree). Assert `[ ! -e "$WORK/.env" ] && [ ! -e "$WORK/data" ]`, else fail
   `SMOKE FAIL: the copy is not clean`.
4. `export COMPOSE_PROJECT_NAME=evertold-quickstart` so the doc's literal `docker compose …`
   commands cannot touch a developer's own `evertold` project, and `cd "$WORK"`.
5. `trap cleanup EXIT`. `cleanup`, in this order: keep the exit status; on failure
   `smoke_dump_logs docker compose`; wipe the trial data through the app image, because on Linux
   the entrypoint `chown`s `data/` to uid 10001 and the runner user cannot delete it —
   `docker compose run --rm --no-deps --entrypoint sh app -c 'rm -rf /data/* /data/.[!.]*' || true`
   (the image starts as root; `scripts/entrypoint.sh` drops privileges only on its normal path —
   confirm in the Dockerfile that no `USER` line changes that); then
   `docker compose down -v --remove-orphans`; then `rm -rf "$SCRATCH"`; exit with the kept status.
   Every cleanup command is `|| true` so one failure does not skip the rest.
6. Doc steps, literally:
   - `cp .env.example .env`.
   - Read the env lines: the `KEY=VALUE` lines (`^[A-Z][A-Z0-9_]*=`) between
     `<!-- quickstart-env:start -->` and `<!-- quickstart-env:end -->` in `$QS`. Fail if fewer
     than 2. For each, replace the `^KEY=` line in `.env` (awk, not sed — values contain `/` and
     `:`), appending if absent.
   - `docker compose up -d --build`.
   - `body=$(smoke_wait_healthy "$BASE")`; `smoke_assert_wal "$body"`.
   - Poll up to 30 s: `line=$(docker compose logs app | grep -i "setup code" | tail -1)`;
     extract the code with `sed -nE 's/.*Setup code: ([^ ]+).*/\1/p'` (confirm against the
     format in `auth/setup_code.py`; adjust the pattern if the code can contain spaces).
7. Become the Steward: `PW1` = 24 random hex chars (`od -An -N12 -tx1 /dev/urandom | tr -d ' \n'`),
   `curl -fsS -c "$SCRATCH/steward.jar" -X POST "$BASE/api/auth/bootstrap" -H 'Content-Type: application/json' -d "{\"setup_code\":\"$CODE\",\"display_name\":\"Quickstart Steward\",\"password\":\"$PW1\"}"`.
8. `smoke_claim_roundtrip "$BASE" "$SCRATCH/steward.jar" "$SCRATCH" "http://localhost:8081"` —
   the URL-prefix check proves the `EVERTOLD_PUBLIC_BASE_URL` edit took effect.
9. Password reset from the User Guide: extract from `$UG` the lines from the one starting
   `docker compose exec -u evertold app python -c "` through the next line that is exactly `"`
   (awk). Fail `SMOKE FAIL: password-reset block not found in docs/USER-GUIDE.md` if empty.
   Substitute `'Sam'` → `'Quickstart Steward'` and `YOUR_NEW_PASSWORD` → `PW2` (fresh random);
   insert `-T` after `exec` (no TTY in CI or under a script — comment why; the rest stays
   literal); run it with `bash -c`. Then assert `POST /api/auth/login` with `PW2` returns 200
   and with `PW1` returns 401 (`-o /dev/null -w '%{http_code}'`, no `-f`).
10. `echo "QUICKSTART SMOKE OK"`.

### Step 4 — justfile recipe, CI workflow, auto-merge list
**Model:** sonnet — config modelled on `worker-image.yml`.

- `justfile`, after `smoke:`: 
  ```
  # The README/docs/QUICKSTART.md trial, followed literally from a clean copy of the working
  # tree (no .env, no data/). Needs Docker and port 8081 free. CI: .github/workflows/compose-smoke.yml.
  quickstart-smoke:
      bash scripts/quickstart-smoke.sh
  ```
  Reword the `smoke:` comment to "requires Docker; runs on any Docker host". Add
  `quickstart-smoke` to `check-ops`'s dependencies after `smoke`.
- New `.github/workflows/compose-smoke.yml`: `name: Compose smoke`; header comment (why it exists:
  the only CI job that builds the app image and follows the quickstart; listed in
  `dependabot-auto-merge.yml` — rename both together); `on:` push to `main`, `pull_request`,
  `workflow_dispatch` (no path filter — see strategy); `permissions: contents: read`;
  `concurrency` like `worker-image.yml`; job `smoke`, name `Compose smoke (quickstart + claim round-trip)`,
  `runs-on: ubuntu-latest`, `timeout-minutes: 30`; steps: pinned checkout, pinned setup-just,
  `- name: Compose smoke (dev-seed path)` `run: just smoke`,
  `- name: Quickstart, followed literally` `run: just quickstart-smoke`.
- `.github/workflows/dependabot-auto-merge.yml:20`: `workflows: [CI, Worker image, Compose smoke]`.

### Step 5 — Tests
**Model:** sonnet — from the Tests table.

New `backend/tests/test_quickstart_docs.py` (pure file reads, no fixtures, not ops-marked) and
one test appended to `backend/tests/test_ci_workflow.py`. Import `REPO_ROOT` from `repo_docs`.
Put a small `env_block(markdown) -> dict[str, str]` (the marker-block `KEY=VALUE` reader) in
`backend/tests/repo_docs.py` so the README comparison and the marker test share it.

### Step 6 — The clean-clone proof run, and the record
**Model:** sonnet — runs commands and edits docs from what it observes.

1. Stop any local stack on 8081. Run `just quickstart-smoke` with `run_in_background` (the
   first image build can pass the 600 s foreground ceiling) and wait for it to exit. Fix every
   failure at its source: a doc step that needed knowledge not in the doc → fix the doc; a
   script bug → fix the script. **An app bug → stop and ask the user before fixing**
   (scope rule for incidental bugs).
2. Literal manual walk-through: in a new empty folder outside the repo, `git clone <repo root> evertold`
   (the local repo stands in for the public URL until phase 6; everything uncommitted in this
   phase is docs/scripts, not app code), then follow `docs/QUICKSTART.md` steps 2–6 exactly as
   written in a browser on this machine, including the PowerShell variants. Note every place
   you had to know something the page does not say, and fix the page.
3. Step 7 (phone) needs the user: ask them to do it with the instance from 2 still running
   and report what they saw; fix the page from their report.
4. Append rows to § Tested runs: `| 2026-MM-DD | Windows 11 (Docker Desktop) | <docker --version> | just quickstart-smoke | pass |`
   and `| … | … | … | manual, steps 1–7, phone: <model/browser> | pass |`. After the first green
   `Compose smoke` run on a PR, the user (or phase 3) adds `| … | ubuntu-latest | … | CI | pass |`.
5. Tear down the manual instance (`docker compose down`, delete the folder).

## Tests
Shared helper file: `backend/tests/repo_docs.py` (phase 1) gains `env_block()`.

| Test | Setup | Expected |
|---|---|---|
| `test_quickstart_env_block_present_once` | `docs/QUICKSTART.md` | exactly one start and one end marker; `env_block()` has ≥ 2 keys, includes `EVERTOLD_COOKIE_SECURE` and `EVERTOLD_PUBLIC_BASE_URL` |
| `test_readme_quickstart_env_matches_quickstart_doc` | `KEY=VALUE` lines in fenced blocks inside README's `## Quickstart` section | equal (as dict) to `env_block(QUICKSTART.md)` |
| `test_readme_and_quickstart_clone_the_same_url` | `git clone ` lines in both files | identical URL |
| `test_user_guide_reset_block_found_once` | `docs/USER-GUIDE.md` | exactly one line starting `docker compose exec -u evertold app python -c "`; the block to the closing `"` contains `'Sam'` and `YOUR_NEW_PASSWORD` |
| `test_quickstart_smoke_reads_the_doc` | `scripts/quickstart-smoke.sh` text | contains `quickstart-env:start`, `quickstart-env:end`, `docs/USER-GUIDE.md`, `COMPOSE_PROJECT_NAME=` |
| `test_env_block_ignores_lines_outside_markers` | md string with a `FOO=1` line before the start marker and `BAR=2` inside | `{"BAR": "2"}` |
| `test_compose_smoke_workflow_runs_both_smoke_recipes` (in `test_ci_workflow.py`) | `.github/workflows/compose-smoke.yml` | exists; `_invoked_recipes()` ⊇ `{"smoke", "quickstart-smoke"}`; has a `pull_request` trigger |
| existing `test_dependabot_auto_merge_waits_on_every_pull_request_workflow` | updated auto-merge list | green |
| existing ops tests touching `compose-smoke.sh` (`test_ops_compose.py`, `test_nas_scripts_functional.py`) | refactored script | green |

## Verification
- `just check-fast` (lint at 0 warnings + unit tests, both stacks).
- `just test-api-ops` (this phase touches `scripts/` and the compose smoke).
- `just lint-docs`.
- `just smoke` then `just quickstart-smoke` on the dev box (Docker Desktop) — both end in their
  OK line; `docker ps -a --filter name=evertold-quickstart` is empty afterwards and no
  `evertold-quickstart.*` folder is left in the temp dir.
- Manual walk-through and phone check per Step 6, recorded in `docs/QUICKSTART.md` § Tested runs.
- After the branch is pushed (user's action): the `Compose smoke` workflow is green on the PR.
