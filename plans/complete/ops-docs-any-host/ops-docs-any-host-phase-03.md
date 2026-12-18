## Phase Context
Phase 3 of 4. Phase 1 added the docs accuracy guard (`backend/tests/repo_docs.py`,
`backend/tests/test_ops_docs_accuracy.py`); phase 2 added `docs/QUICKSTART.md` (track 1),
`scripts/quickstart-smoke.sh`, `scripts/lib/smoke.sh` and the `Compose smoke` workflow. This
phase rewrites track 2 — `docs/ops/DEPLOY.md` — and `docs/ops/UPDATE.md` for any always-on
Linux box, NAS or VPS, moves the maintainer's PowerShell tooling into an optional section, and
makes the updater scripts find their own paths. Strategy:
`plans/ops-docs-any-host/strategy-ops-docs-any-host.md`.
Run after `ops-docs-any-host-phase-02.md` is complete and green. Sized for one `/implement-plan`
session; if interrupted, re-run `/implement-plan <this file>` — it resumes from its checkpoint.

# Plan: DEPLOY and UPDATE for any host

## Context
DEPLOY.md says "the family NAS", clones to `/volume1/docker/evertold/repo`, uses `just` for
every command, lets a stranger reach first boot without the two backup settings
`docker-compose.prod.yml` refuses to start without, skips §10, and keeps DSM-only failure modes
in the general troubleshooting table. UPDATE.md is titled "Updating the NAS deployment" and
leads with a push-button PowerShell flow. `scripts/nas-update.sh` and
`scripts/nas-install-schedule.sh` default to `/volume1/...`, so on any other host the documented
schedule silently points at nothing.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Current deploy runbook (§1 "How the container serves the app" stays) | `docs/ops/DEPLOY.md` |
| Current update runbook; the sudoers block is pinned by a test | `docs/ops/UPDATE.md`; `backend/tests/test_ops_deploy_scripts.py:592-617` (`$SudoersGrantBody` must appear whole in UPDATE.md) |
| Updater defaults to make self-locating | `scripts/nas-update.sh:12-27` (`REPO_DIR`, `LOG_FILE`, `STAMP_FILE`, `STATUS_FILE`, `LOCK_DIR`) |
| Schedule installer (writes `SCRIPT >> LOG` into `/etc/crontab`, runs `SCRIPT` directly, so `$0` is absolute) | `scripts/nas-install-schedule.sh:12-13,49` |
| Functional harness for both scripts (`$BASH_ENV` stubs, `_posix()`) | `backend/tests/test_nas_scripts_functional.py` |
| How the PowerShell deploy invokes the updater over ssh | `scripts/nas-deploy.ps1` (grep `nas-update.sh`) |
| Production compose: forces `EVERTOLD_TRUSTED_PROXY=cloudflare`, `:?` on `CLOUDFLARE_TUNNEL_TOKEN`, `LITESTREAM_REPLICA_PATH`, `RESTIC_PASSWORD_FILE` | `docker-compose.prod.yml:34-40,108,148` |
| Ingress settings table (link, never restate) | `docs/ops/HARDENING.md#deployment-shapes` |
| Existing ingress idea to cite | `docs/FUTURE-IDEAS.md` item 21 (Tailscale Funnel) |
| Prod recipes to show as shorthand | `justfile` `prod-up`, `prod-rebuild`, `prod-logs`, `prod-down`, `nas-env`, `nas-deploy`, `nas-logs`, `ckpt-nas-*` |
| Docs guard | `backend/tests/test_ops_docs_accuracy.py` |

## Approach
Rewrite both pages around a single folder variable, `$EVERTOLD_HOME` (examples
`/opt/evertold`; the clone is `$EVERTOLD_HOME/repo`), show the raw
`docker compose -f docker-compose.yml -f docker-compose.prod.yml …` command everywhere with the
`just` recipe as an optional shorthand, and move every Synology fact into a labelled
`## Example: Synology DSM` section (DEPLOY) or subsection (UPDATE). The updater scripts derive
their defaults from their own path so the docs' generic cron line works unchanged on any host
and resolves to today's exact paths on the maintainer's NAS. Ingress alternatives get one
paragraph, the HARDENING link, and an honest limit (the production file assumes the tunnel and
carries the backups) — decided with the user; a proxy-shaped compose file is a FUTURE-IDEAS
item (phase 4 files it). A small guard pins the "who / you need / time" header on each runbook.

## Implementation Steps
**Model profile:** 0 opus · 5 sonnet · 0 haiku

### Step 1 — Self-locating defaults in the updater scripts
**Model:** sonnet — two small edits with a functional test harness behind them.

`scripts/nas-update.sh`, replacing the hard-coded defaults at lines 12–27 (keep every
`${VAR:-…}` override working exactly as before; compute before any `cd`):
```sh
# Defaults derive from where this script lives: <EVERTOLD_HOME>/repo/scripts/nas-update.sh.
# On the maintainer's Synology NAS that is /volume1/docker/evertold, as before; anywhere else
# it is wherever the clone is. Every value can still be overridden from the environment.
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_DIR="${REPO_DIR:-$(dirname "$SCRIPT_DIR")}"
EVERTOLD_HOME="${EVERTOLD_HOME:-$(dirname "$REPO_DIR")}"
LOG_FILE="${LOG_FILE:-$EVERTOLD_HOME/update.log}"
STAMP_FILE="${STAMP_FILE:-$EVERTOLD_HOME/.deployed_commit}"
STATUS_FILE="${STATUS_FILE:-$EVERTOLD_HOME/deploy-status.json}"
LOCK_DIR="${LOCK_DIR:-$EVERTOLD_HOME/.nas-update.lock}"
```
Keep the existing comments that sit between those lines. Check `scripts/nas-deploy.ps1`: if it
runs the updater as a file path (`sh <repo>/scripts/nas-update.sh`), `$0` is that path and this
works; if it pipes the script text to a shell, `$0` is the shell — then keep passing `REPO_DIR`
explicitly from the PowerShell side and say so in the comment.

`scripts/nas-install-schedule.sh`, lines 12–13:
```sh
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
SCRIPT="$SCRIPT_DIR/nas-update.sh"
LOG="$(dirname "$(dirname "$SCRIPT_DIR")")/update.log"
```
Update its header: it edits `/etc/crontab` (the system crontab with a user column, present on
DSM and most Linux distributions); the "does not look like a DSM system crontab" message
becomes "…a system crontab (with a user column)". Update the module docstring paragraph in
`backend/tests/test_nas_scripts_functional.py:15-19` that says `SCRIPT` is hard-coded.

### Step 2 — Rewrite `docs/ops/DEPLOY.md` (track 2)
**Model:** sonnet — prose to a fixed outline, every command checked by the phase-1 guard.

Outline (renumber so there is no gap; update every inbound anchor — `grep -rn 'DEPLOY.md#' docs README.md`):
```
# Running Evertold for your family
**Who this is for:** whoever looks after the family's tech, installing Evertold on a machine that stays on.
**You need:** an always-on Linux machine with Docker Engine + Compose v2 (a NAS that runs Docker, a
  mini-PC, or a small VPS), a domain (~$10/year), a free Cloudflare account, and a second disk or
  machine for backups. `just` is optional — every step shows the plain docker compose command.
**Time:** 1–2 hours, plus up to a day waiting for DNS.
Tried it locally first? → ../QUICKSTART.md. This page is track 2.

## 1. What you're building          (generalise "family NAS" → "your server"; keep "How the container serves the app")
## 2. Pick a home for it: $EVERTOLD_HOME
   export EVERTOLD_HOME=/opt/evertold ; sudo mkdir -p "$EVERTOLD_HOME" ; clone to "$EVERTOLD_HOME/repo"
   Layout box: repo/ (code, .env, data/ = every memory), update.log, deploy-status.json, .deployed_commit.
   Docker install link: https://docs.docker.com/engine/install/ ; Synology users → § Example: Synology DSM.
## 3. Put the domain on Cloudflare DNS   (unchanged)
## 4. Create the tunnel                  (name it `evertold`; "paste into CLOUDFLARE_TUNNEL_TOKEN in .env on your server")
## 5. Route the hostname                 (unchanged, incl. the app:8000 explanation)
## 6. Fill in .env
   cp .env.example .env ; chmod 600 .env ; EVERTOLD_PUBLIC_BASE_URL, EVERTOLD_COOKIE_SECURE=1, SMTP block.
   NEW "### The two backup settings the production stack will not start without":
   LITESTREAM_REPLICA_PATH (a folder on a different physical disk; mkdir it first — Docker would
   otherwise create it as an empty root-owned folder on whatever disk the path lands on) and
   RESTIC_PASSWORD_FILE (create: mkdir -p secrets && openssl rand -base64 32 > secrets/restic-password
   && chmod 600 secrets/restic-password; keep a copy off this machine — without it no snapshot can be read;
   a missing file makes Docker mount an empty directory in its place). RESTIC_REPOSITORY → BACKUPS.md.
## 7. First boot
   docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build   (shorthand: just prod-up)
   ps / curl /api/health / open /setup / setup code from `… logs app | grep -i "setup code"` (same wording as QUICKSTART).
## 8. Check nothing is exposed on your network      (<server-lan-ip>; keep the override-file explanation)
## 9. Set up backups before you invite anyone       (bold; "your memories live in one SQLite file: repo/data/evertold.db"; → BACKUPS.md, RESTORE-DRILL.md)
## 10. Keep it updated                              (→ UPDATE.md: by hand, or the optional schedule)
## 11. Other ways in: your own reverse proxy, or Tailscale
   One paragraph: Caddy/nginx/Traefik with TLS, or Tailscale (tailnet-only or Serve/Funnel), each
   needs the EVERTOLD_COOKIE_SECURE / EVERTOLD_TRUSTED_PROXY / EVERTOLD_TRUSTED_PROXY_HOPS values in
   HARDENING.md#deployment-shapes, and the app port must be reachable only from the proxy — a
   trusting mode on an open port lets anyone forge their address past the rate limits (link
   HARDENING.md#the-evertold_trusted_proxy-contract; phase 2 of the release made it fail closed).
   Then plainly: docker-compose.prod.yml is built for the tunnel — it forces
   EVERTOLD_TRUSTED_PROXY=cloudflare, requires the tunnel token, and is also the file that runs the
   backups. Going without the tunnel today means writing your own compose override and running
   backups yourself; a ready-made file is ../FUTURE-IDEAS.md item 25 (Tailscale Funnel: item 21).
## 12. Troubleshooting       general rows only, "NAS" → "server"; DSM-only rows move to the Synology section
## 13. Deliberately not doing: Cloudflare Access on family paths   (unchanged)
## Example: Synology DSM
   EVERTOLD_HOME=/volume1/docker/evertold; Container Manager provides Docker; DSM's docker socket is
   root-only (run compose with sudo, or the sudoers rule in UPDATE.md's helper-scripts section);
   /volume1/docker is world-readable → the chmod 600 matters; a second volume for LITESTREAM_REPLICA_PATH
   (e.g. /volume2/backup/evertold). "### Synology troubleshooting": the docker.sock, NanoCPUs/CFS
   and live-restore DNS rows moved verbatim from §12.
```

### Step 3 — Restructure `docs/ops/UPDATE.md`
**Model:** sonnet — reorganise existing content; the sudoers block is test-pinned.

```
# Updating Evertold
**Who this is for:** whoever runs the server. **You need:** shell access to it; DEPLOY.md done.
**Time:** about 10 minutes by hand; zero once scheduled.
(keep the CHECKPOINTS pointer and the non-root note)
## The ways an update happens     table: By hand (the default) | Scheduled (optional) | Push-button from your own computer (optional helper scripts)
## By hand                        the existing numbered steps 1–13, with
   cd "$EVERTOLD_HOME/repo" && git pull --ff-only ; docker compose -f … -f … up -d --build (just prod-rebuild);
   logs via `… logs -f --tail 100` (just prod-logs); rollback; image bumps; status file at
   "$EVERTOLD_HOME/deploy-status.json"; forced rebuild `rm "$EVERTOLD_HOME/.deployed_commit"`; lock dir; disk cleanup.
   `just check-ops` stays, labelled "needs just and Docker on the server".
## Automatic updates (optional)
   What scripts/nas-update.sh does (named for where it first ran; works on any Linux Docker host;
   finds its own paths). Unattended fetch needs a deploy key (from DEPLOY §11 old text).
   Generic: a root crontab line — copy the exact shape `sudo sh scripts/nas-install-schedule.sh --dry-run` prints:
   `*/15 * * * * <EVERTOLD_HOME>/repo/scripts/nas-update.sh >> <EVERTOLD_HOME>/update.log 2>&1` for `sudo crontab -e`,
   or run the installer on hosts with a system /etc/crontab. Verify: tail update.log for
   `=== auto-update finished (no-op) ===`. DEPLOY_ALERT_URL webhook. Every override variable the
   script reads (REPO_DIR, LOG_FILE, … from its header).
   ### Synology DSM   the installer, DSM upgrades rewriting /etc/crontab, Task Scheduler alternative, root-only socket.
## Optional: push-to-NAS helper scripts
   First sentence: "Not needed to run Evertold. The maintainer deploys from a Windows PC to a Synology
   NAS with these; they need PowerShell, ssh and the `EVERTOLD_NAS_*` settings (docs/CONFIGURATION.md)."
   Then the current "Push-button from the dev box" content (just nas-deploy / nas-env / nas-logs,
   scripts/sync-env-to-nas.ps1, scripts/lib/NasConfig.ps1, the sudoers rule block — byte-for-byte
   unchanged so test_ops_deploy_scripts.py stays green), and a pointer to CHECKPOINTS.md for the
   ckpt-nas-* recipes.
```
Fix every inbound link to the old `#push-button-from-the-dev-box` anchor
(`grep -rn 'push-button-from-the-dev-box' docs scripts README.md .env.example`) — scripts may print it.

### Step 4 — Runbook-header guard + updater tests
**Model:** sonnet — from the Tests table.

- `backend/tests/test_ops_docs_accuracy.py`: add
  `RUNBOOKS = [docs/QUICKSTART.md, docs/ops/DEPLOY.md, docs/ops/UPDATE.md]` (phase 4 extends it to
  all seven ops runbooks) and `test_every_runbook_opens_with_who_needs_time`: within the first
  15 lines after the `# ` title, lines starting `**Who this is for:**`, `**You need:**`,
  `**Time:**` all appear. If QUICKSTART's phase-2 header used different words, align it to these.
- `backend/tests/test_nas_scripts_functional.py`: the two self-locating tests below (marked
  `ops` like their neighbours).

### Step 5 — Run the guards, fix the prose they flag
**Model:** sonnet — inline fix loop.

`cd backend && uv run pytest -q tests/test_ops_docs_accuracy.py tests/test_ops_deploy_scripts.py`
and `just lint-docs`; fix the docs until green. Re-read DEPLOY.md top to bottom as a stranger
with a plain Ubuntu VPS: every step either works there or is inside the Synology section.

## Tests
Shared helper file: `backend/tests/repo_docs.py`; functional harness in `backend/tests/test_nas_scripts_functional.py`.

| Test | Setup | Expected |
|---|---|---|
| `test_every_runbook_opens_with_who_needs_time` | the three RUNBOOKS | all three markers in each header |
| `test_nas_update_defaults_follow_the_script_location` | copy `scripts/nas-update.sh` into `tmp/home/repo/scripts/`, existing stubs, unset `REPO_DIR`/`LOG_FILE`/`STAMP_FILE`/`STATUS_FILE` | `tmp/home/update.log` is written and the stamp/status land under `tmp/home/` (no `/volume1` path touched) |
| `test_nas_update_env_overrides_still_win` | as above but `LOG_FILE=tmp/other.log` | log written to `tmp/other.log`, not `tmp/home/update.log` |
| `test_install_schedule_dry_run_names_its_own_location` | `sh <copy at tmp/home/repo/scripts/nas-install-schedule.sh> --dry-run` | printed cron line contains `<tmp>/home/repo/scripts/nas-update.sh` and `<tmp>/home/update.log`, absolute |
| existing `test_ops_deploy_scripts.py` sudoers-block test | UPDATE.md restructured | green |
| existing `test_ops_docs_accuracy.py` (phase 1) | rewritten docs | green |

## Verification
- `just check-fast` (lint at 0 warnings + unit tests, both stacks).
- `just test-api-ops` (this phase touches `scripts/nas-update.sh` and `scripts/nas-install-schedule.sh`).
- `just lint-docs`.
- `grep -n '/volume[0-9]' docs/ops/DEPLOY.md docs/ops/UPDATE.md` — every hit sits under
  `## Example: Synology DSM`, a `### Synology …` heading, or `## Optional: push-to-NAS helper scripts`.
- `sh scripts/nas-install-schedule.sh --dry-run` from the repo root on the dev box (Git Bash) —
  the printed block names this checkout's absolute `scripts/nas-update.sh`.
- Human read-through: the user reads DEPLOY.md §§ 2, 6, 11 as if installing on a VPS.
