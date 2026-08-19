# Plan: NAS Testing Loop & State Checkpoints — Phase 1: NAS updater hardening + schedule

## Phase Context

Phase 1 of 5. Phase 12 already shipped `scripts/nas-update.sh`, the production compose profile,
and `docs/ops/{DEPLOY,UPDATE}.md`. This phase fixes the one defect that makes the updater unsafe
to schedule — it keys its rebuild off `git pull` printing "Already up to date", so a single
failed build strands the stack on a stale image forever — then puts it on a NAS schedule and
records every run in a machine-readable status file.

Strategy index: `plans/nas-testing-checkpoints/strategy-nas-testing-checkpoints.md`.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| The current updater, and the `-f` pair that keeps the NAS tunnel-only | `scripts/nas-update.sh` |
| Stamp-file deploy, fetch/ff-or-reset, `trap ... ERR` — the exact fix, already battle-tested | `C:\Users\localuser\dev\personal-agents\scripts\nas-update.sh` |
| POSIX-sh style used by NAS-side scripts (`set -eu`, unset-means-off, never fail the caller) | `ops/backup/uptime-ping.sh` |
| Cron schedule style and comment density | `ops/backup/crontab` |
| The update runbook this phase amends | `docs/ops/UPDATE.md` |
| Deploy guide whose §10/§11 tail this phase appends to | `docs/ops/DEPLOY.md` |
| Compose command that must not pick up `docker-compose.override.yml` | `justfile` recipe `prod-rebuild` |

**Environment note:** everything in this phase runs on Synology DSM. No `just`, no `uv`, no
`bash`-only constructs beyond what DSM's bash provides. Use `docker compose` directly.

## Approach

Port `personal-agents`' stamp-file design onto Evertold's updater verbatim in shape, adapted in
detail: Evertold's deploy branch is `main`, its repo dir is `/volume1/docker/evertold/repo`, its
compose invocation is the explicit `-f` pair, and it has no price-tracker database to write an
alert row into. In place of that alert, write a `deploy-status.json` next to `update.log` on
every run (success or failure) and optionally ping a URL — the same "unset means the feature is
off, not broken" convention `uptime-ping.sh` already uses. Scheduling gets its own installer
script rather than a hand-edited crontab, because DSM rewrites `/etc/crontab` and the failure
mode (a schedule that silently stopped) is exactly what this phase exists to eliminate.

Rejected: running the updater from inside a container on the existing `backup` service's cron.
That needs the Docker socket mounted into a container, which trades a scheduling nicety for a
root-equivalent escalation on the NAS.

## Implementation Steps

### Step 1 — Rewrite `scripts/nas-update.sh` around a deploy stamp

**Model:** opus — the stranding bug is a silent-failure invariant, and the fetch/reset branch decides whether a deploy clone can recover from a force-push.

Rewrite `scripts/nas-update.sh` end to end. Keep the existing `COMPOSE` definition and its
comment verbatim (the `-f` pair is load-bearing for tunnel-only). Structure:

```bash
#!/bin/bash
set -euo pipefail

REPO_DIR="${REPO_DIR:-/volume1/docker/evertold/repo}"
LOG_FILE="${LOG_FILE:-/volume1/docker/evertold/update.log}"
# Commit whose images are actually built and running. Written ONLY after a fully successful
# deploy, so a failed build is retried on the next run. Keying the rebuild off `git pull`
# output instead strands the deployment forever: the pull moves HEAD before the build runs,
# so once a build fails every later run sees "Already up to date", skips --build, and the
# stale image keeps serving. (personal-agents sat six nights on a stale commit this way.)
STAMP_FILE="${STAMP_FILE:-/volume1/docker/evertold/.deployed_commit}"
STATUS_FILE="${STATUS_FILE:-/volume1/docker/evertold/deploy-status.json}"
DEPLOY_BRANCH="${DEPLOY_BRANCH:-main}"
HEALTH_URL="${HEALTH_URL:-http://localhost:8000/api/health}"
# Unset means the feature is off, not broken (same convention as ops/backup/uptime-ping.sh).
DEPLOY_ALERT_URL="${DEPLOY_ALERT_URL:-}"

COMPOSE="docker compose -f docker-compose.yml -f docker-compose.prod.yml"
```

Then, in order:

1. `log()` — `echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*" >> "$LOG_FILE"`. **Compute the timestamp
   inside the function.** The current script captures `TIMESTAMP` once at the top, so every line
   of a multi-minute build carries the start time.
2. `write_status <result> <detail>` — writes `$STATUS_FILE` as one JSON object with keys
   `result` (`"ok"` | `"noop"` | `"failed"`), `detail`, `deployed_commit`, `target_commit`,
   `finished_at` (UTC ISO-8601, `date -u '+%Y-%m-%dT%H:%M:%SZ'`). Build it with a plain heredoc;
   escape `detail` with `sed 's/"/\\"/g'`. Must never itself fail the script — wrap the write in
   `|| log "status write failed (non-fatal)"`.
3. `alert <message>` — if `$DEPLOY_ALERT_URL` is non-empty,
   `curl -fsS --max-time 10 --data-urlencode "msg=$1" "$DEPLOY_ALERT_URL" >/dev/null 2>&1 || true`.
   Never fails the deploy.
4. `on_error()` + `trap 'on_error $LINENO' ERR` — logs
   `"!!! auto-update FAILED at line $1 — deploy stamp left at '${DEPLOYED:-none}'; next run retries the build"`,
   calls `write_status failed "..."` and `alert`. Declare `DEPLOYED=""` and `TARGET=""` before
   the trap so the message is well-defined on an early failure.
5. `cd "$REPO_DIR"`, then `git config --global --add safe.directory "$REPO_DIR"` (keep).
6. **Fetch, then fast-forward or hard-reset** — replaces `git pull --ff-only`:
   ```bash
   git fetch origin 2>&1 | tee -a "$LOG_FILE"
   if git merge-base --is-ancestor HEAD "origin/$DEPLOY_BRANCH"; then
       git merge --ff-only "origin/$DEPLOY_BRANCH" 2>&1 | tee -a "$LOG_FILE"
   else
       log "HEAD $(git rev-parse --short HEAD) is not an ancestor of origin/$DEPLOY_BRANCH — history diverged; hard-resetting the deploy clone"
       alert "Evertold deploy clone had diverged from origin/$DEPLOY_BRANCH (force-push or rebase) and was hard-reset"
       git reset --hard "origin/$DEPLOY_BRANCH" 2>&1 | tee -a "$LOG_FILE"
   fi
   ```
   Comment it with *why*: this clone is a deploy artifact, never a source of truth, and
   `--ff-only` aborts forever once `main` is rebased or force-pushed.
7. `TARGET=$(git rev-parse HEAD)`; `DEPLOYED=$(cat "$STAMP_FILE")` when the stamp exists.
8. **No-op path** — when `[ "$TARGET" = "$DEPLOYED" ]`: log
   `"images already built from $TARGET — ensuring containers are running (no rebuild)"`,
   run `$COMPOSE up -d`, `write_status noop "no new commits"`, `exit 0`.
9. **Deploy path** — log `"deploying $TARGET (last successful deploy: ${DEPLOYED:-none})"`, then
   `$COMPOSE up -d --build 2>&1 | tee -a "$LOG_FILE"`.
10. **Health gate before stamping.** Poll `$HEALTH_URL` up to 24 times at 5s intervals with
    `curl -fsS --max-time 5`. On timeout, `log`, `alert`, `write_status failed "health check never passed"`,
    and `exit 1` **without writing the stamp** — a container that built but will not serve is a
    failed deploy, and the next run must retry it.

    > Note: `/api/health` is not published to the LAN under the prod profile. Run the curl from
    > inside the container so it works regardless:
    > `$COMPOSE exec -T app curl -fsS --max-time 5 http://localhost:8000/api/health`.
    > Make `HEALTH_URL` the in-container URL and keep the `exec -T` wrapper in the script.
11. Only now: `echo "$TARGET" > "$STAMP_FILE"`, `write_status ok "deployed $TARGET"`,
    `log "=== auto-update finished (deployed $TARGET) ==="`.

Set the file executable (`git update-index --chmod=+x scripts/nas-update.sh`); `.gitattributes`
already exists — verify `*.sh` is marked `eol=lf` there and add it if not, or DSM will reject the
script with `bad interpreter: /bin/bash^M`.

### Step 2 — Add `scripts/nas-install-schedule.sh`

**Model:** sonnet — a new self-contained POSIX script, fully specified below, with a `--dry-run` that makes a mistake visible before it touches the NAS.

New file `scripts/nas-install-schedule.sh`, run **on the NAS** as root (`sudo sh scripts/nas-install-schedule.sh`).

```
Usage: nas-install-schedule.sh [--interval "*/15 * * * *"] [--remove] [--dry-run]
```

Behaviour:
- Defaults: `INTERVAL="${INTERVAL:-*/15 * * * *}"`, `SCRIPT="/volume1/docker/evertold/repo/scripts/nas-update.sh"`,
  `LOG="/volume1/docker/evertold/update.log"`, `CRONTAB="/etc/crontab"` (DSM's system crontab —
  note that DSM's format has a **user column**: `min hour dom mon dow user command`).
- The managed block is delimited by literal marker lines so re-running is idempotent and
  `--remove` is exact:
  ```
  #== evertold-auto-update BEGIN (managed by scripts/nas-install-schedule.sh) ==
  */15 * * * *	root	/volume1/docker/evertold/repo/scripts/nas-update.sh >> /volume1/docker/evertold/update.log 2>&1
  #== evertold-auto-update END ==
  ```
  DSM's crontab requires **tab** separators between the five time fields, the user, and the
  command. Emit real tabs (use `printf '%s\t%s\t%s\n'`), not spaces — DSM silently drops a
  space-separated line.
- Always: back up `$CRONTAB` to `$CRONTAB.evertold.bak` first; strip any existing managed block
  with `sed '/^#== evertold-auto-update BEGIN/,/^#== evertold-auto-update END/d'`; append the new
  block unless `--remove`; write via a temp file + `mv` so a half-written crontab is impossible.
- Refuse with exit 1 and a clear message when: not root (`[ "$(id -u)" -eq 0 ]`), `$SCRIPT` is not
  executable, or `$CRONTAB` does not exist.
- Reload: `synoservice --restart crond 2>/dev/null || /usr/syno/sbin/synoservicectl --restart crond 2>/dev/null || service crond restart`,
  falling back through those in order and warning (not failing) if all three miss — the block is
  installed either way and DSM picks it up on reboot.
- `--dry-run` prints the resulting crontab block and the reload command, and touches nothing.
- Print, at the end, the DSM Task Scheduler alternative in two lines: **Control Panel → Task
  Scheduler → Create → Scheduled Task → User-defined script**, run as `root`, command
  `/volume1/docker/evertold/repo/scripts/nas-update.sh`. That route survives DSM upgrades that
  rewrite `/etc/crontab`, so it is the recommended path and this script is the scriptable one.

### Step 3 — Amend `docs/ops/UPDATE.md`

**Model:** haiku — documentation edits against text specified below, no judgment calls.

At the top of `docs/ops/UPDATE.md`, before the current step 1, insert a short section
**"The three ways an update happens"**:

| Route | Command | When |
|---|---|---|
| Scheduled | nothing — `scripts/nas-update.sh` on the NAS schedule | The default. Push to `main`, it lands within the interval. |
| Push-button from the dev box | `just nas-deploy` (phase 2) | An active testing session where you need *this* commit up *now*. |
| By hand on the NAS | the numbered steps below | Troubleshooting, or a rollback. |

Then append two items to the existing numbered list:

- **10. Checking whether the last automatic update worked** —
  `cat /volume1/docker/evertold/deploy-status.json` gives `result`, `detail`, `deployed_commit`
  and `finished_at` in one line. `result: "failed"` means the stack is still serving
  `deployed_commit`, and the next scheduled run will retry the build — the stamp is deliberately
  not advanced on failure. `tail -50 /volume1/docker/evertold/update.log` has the detail.
- **11. Forcing a rebuild** — `rm /volume1/docker/evertold/.deployed_commit` and run
  `scripts/nas-update.sh`. With no stamp it always rebuilds. Never edit the stamp to a commit
  that was not actually built.

Add a row to the existing troubleshooting table:

| `deploy-status.json` says `"failed"` with `"health check never passed"` | — | The image built but the app never answered `/api/health` | `just prod-logs` — this is almost always a migration gate (rows 1–3 above) or a bad `.env`. The stamp was not advanced, so fixing the cause and re-running the updater completes the deploy. |

### Step 4 — Amend `docs/ops/DEPLOY.md` with a scheduling section

**Model:** haiku — a new documentation section whose content is fully specified.

Insert a new **`## 11. Put the updater on a schedule`** immediately after the existing
`## 9. Set up backups` (and renumber the two sections currently both numbered `## 10` to `## 12`
and `## 13` — that duplicate numbering is a pre-existing bug in the file; fix it in this step).

Content:

1. Confirm the deploy clone can fetch unattended: `cd /volume1/docker/evertold/repo && git fetch origin`
   must succeed with no prompt. A private repo needs a deploy key at `~/.ssh/id_ed25519` for the
   user the schedule runs as (root), with the public half added to the repo's Deploy Keys.
2. Install: `sudo sh scripts/nas-install-schedule.sh --dry-run` to read the block, then without
   `--dry-run` to install it.
3. Verify: wait one interval, then `tail /volume1/docker/evertold/update.log` — expect a
   `=== auto-update finished (no-op) ===` line.
4. The DSM Task Scheduler alternative, in the same two lines the script prints. Note that a DSM
   major-version upgrade can rewrite `/etc/crontab`; if updates silently stop, re-run the
   installer or switch to Task Scheduler.
5. Optional alerting: set `DEPLOY_ALERT_URL` in the schedule's environment to have failures POST
   to a webhook. Unset means the feature is off, not broken.

### Step 5 — Verify shell syntax and the compose contract

**Model:** haiku — mechanical verification, fully specified commands.

Run and fix anything reported:

```sh
bash -n scripts/nas-update.sh
sh   -n scripts/nas-install-schedule.sh
```

Then confirm `backend/tests/test_ops_compose.py` still passes — it is the existing guard on the
compose invocation, and step 1 must not have changed which `-f` files the updater names:

```
cd backend && uv run pytest tests/test_ops_compose.py -x -q
```

If `test_ops_compose.py` does not already assert that `scripts/nas-update.sh` uses the explicit
`-f docker-compose.yml -f docker-compose.prod.yml` pair, add that assertion here — it is the one
line in the rewritten script whose loss would silently publish port 8081 on the LAN.

## Tests

Shell scripts that run only on DSM cannot be unit-tested from the Windows dev box; the safety
net is the compose-contract test plus explicit manual drills. Both are required.

| Test | Setup | Expected result |
|---|---|---|
| `test_nas_update_uses_explicit_compose_files` (in `backend/tests/test_ops_compose.py`) | Read `scripts/nas-update.sh` as text | Contains `-f docker-compose.yml` and `-f docker-compose.prod.yml`; does **not** contain a bare `docker compose up` without `-f` |
| `test_nas_update_stamps_only_after_build` (same file) | Read `scripts/nas-update.sh` as text | The `> "$STAMP_FILE"` write appears **after** the `up -d --build` line and after the health-gate block; asserts on line indices |
| `test_nas_update_has_no_crlf` (same file) | Read `scripts/nas-update.sh` as **bytes** | `b"\r\n" not in content` — a CRLF checkout is the classic `bad interpreter` failure on DSM |
| Manual: stale stamp | On the NAS, `echo deadbeef > .deployed_commit`, run the script | Rebuilds; log shows `deploying <sha> (last successful deploy: deadbeef)`; stamp ends at the real HEAD |
| Manual: failed build | Point `DEPLOY_BRANCH` at a branch whose build fails, run the script | Exit non-zero; `deploy-status.json` `result: "failed"`; stamp **unchanged**; a second run retries the build rather than reporting a no-op |
| Manual: diverged clone | On the NAS, `git reset --hard HEAD~3 && git commit --allow-empty -m x`, run the script | Logs the hard-reset line, resets onto `origin/main`, deploys |
| Manual: idempotent schedule install | Run `nas-install-schedule.sh` twice, then `--remove` | `/etc/crontab` holds exactly one managed block after two installs, and none after `--remove`; `.evertold.bak` exists |

Shared fixture path: `backend/tests/conftest.py`. The three automated tests need no fixture —
they read files relative to the repo root; follow whatever path helper `test_ops_compose.py`
already uses to locate it rather than adding a second one.

## Verification

```
bash -n scripts/nas-update.sh
sh   -n scripts/nas-install-schedule.sh
cd backend && uv run pytest tests/test_ops_compose.py -x -q
cd backend && uv run ruff check src tests alembic && uv run ruff format --check src tests alembic
just compose-check
```

Then the manual drills on the NAS from the Tests table — at minimum the stale-stamp drill and
one schedule install/verify cycle. Record the result in the phase's commit message.
