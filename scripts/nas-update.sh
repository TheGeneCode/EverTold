#!/bin/bash
set -euo pipefail

# `ssh host "command"` (what nas-deploy.ps1 and the cron schedule both use) runs bash
# non-interactively and non-login, so it sources neither ~/.bashrc nor /etc/profile — any
# PATH addition Package Center made for Container Manager / Docker only applies to an
# interactive shell. Prepend the common Synology locations so this script finds `docker`
# the same way whether it's run by hand, over ssh, or from cron. Harmless if a given path
# doesn't exist on this DSM version — bash just skips it during lookup.
export PATH="/usr/local/bin:/var/packages/ContainerManager/target/usr/bin:/var/packages/Docker/target/usr/local/bin:$PATH"

# Defaults derive from where this script lives: <EVERTOLD_HOME>/repo/scripts/nas-update.sh.
# On the maintainer's Synology NAS that is /volume1/docker/evertold, as before; anywhere else
# it is wherever the clone is. Every value can still be overridden from the environment.
# (Relies on $0 being the script path -- true for `sh /path/nas-update.sh` as nas-deploy.ps1
# runs it and for cron. Computed before any `cd`.)
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=lib/dotenv.sh
. "$SCRIPT_DIR/lib/dotenv.sh"
REPO_DIR="${REPO_DIR:-$(dirname "$SCRIPT_DIR")}"
EVERTOLD_HOME="${EVERTOLD_HOME:-$(dirname "$REPO_DIR")}"
LOG_FILE="${LOG_FILE:-$EVERTOLD_HOME/update.log}"
# Commit whose images are actually built and running. Written ONLY after a fully successful
# deploy, so a failed build is retried on the next run. Keying the rebuild off `git pull`
# output instead strands the deployment forever: the pull moves HEAD before the build runs,
# so once a build fails every later run sees "Already up to date", skips --build, and the
# stale image keeps serving. (personal-agents sat six nights on a stale commit this way.)
STAMP_FILE="${STAMP_FILE:-$EVERTOLD_HOME/.deployed_commit}"
STATUS_FILE="${STATUS_FILE:-$EVERTOLD_HOME/deploy-status.json}"
# A build can run past the next scheduled tick; without a lock two overlapping runs would
# both read the stamp before either writes it and both fire `docker compose up -d --build`.
# `mkdir` is used rather than `flock` — it needs no external binary and is atomic on every
# POSIX filesystem, so it works whether or not DSM's userland ships util-linux's flock(1).
# Tradeoff: a `kill -9` (e.g. a NAS reboot mid-build) can strand this directory, blocking
# future runs until it is removed by hand (`rmdir $LOCK_DIR`) — see docs/ops/UPDATE.md.
LOCK_DIR="${LOCK_DIR:-$EVERTOLD_HOME/.nas-update.lock}"
# Branch to deploy. Unset (the normal case) means "whatever branch the clone has checked out",
# resolved after the `cd` below -- see the comment there.
DEPLOY_BRANCH="${DEPLOY_BRANCH:-}"
# 127.0.0.1, not localhost: "localhost" resolves ::1 first, and with no IPv6 address in the
# container urllib re-raises the *first* address's error, so every probe failure reads as
# "Errno 99 Cannot assign requested address" instead of naming the real one.
HEALTH_URL="${HEALTH_URL:-http://127.0.0.1:8000/api/health}"
# Unset means the feature is off, not broken (same convention as ops/backup/uptime-ping.sh).
DEPLOY_ALERT_URL="${DEPLOY_ALERT_URL:-}"

# DSM's /var/run/docker.sock is `srw-rw---- root root` and DSM ships no `docker` group an
# account could join, so only root can talk to the daemon. Rather than require this whole
# script to run as root, only the docker calls are elevated -- so the one privilege this
# deployment needs is a single sudoers line naming the docker binary (docs/ops/UPDATE.md),
# not "run this file from a git clone as root". Under the root schedule `id -u` is 0 and
# sudo is skipped entirely, so both routes end up making the same docker calls.
# Absolute path: a NOPASSWD sudoers rule matches a command path, and sudo's secure_path
# does not include Synology's package directories.
DOCKER_BIN="${DOCKER_BIN:-$(command -v docker 2>/dev/null || echo docker)}"
# Overridable with the same `${VAR-default}` shape as every path above (no colon, so an
# explicitly empty DOCKER_SUDO= disables elevation): on a host where this account reaches
# the socket directly -- a Linux VPS with the user in the docker group -- there may be no
# sudo at all.
if [ "$(id -u)" -eq 0 ]; then
    DOCKER_SUDO="${DOCKER_SUDO-}"
else
    DOCKER_SUDO="${DOCKER_SUDO-sudo -n}"
fi
DOCKER="${DOCKER_SUDO:+$DOCKER_SUDO }$DOCKER_BIN"

# `--force` rebuilds even when the stamp already matches origin. It lives here rather than
# in the caller so that `just nas-deploy -Force` needs no second remote command to unlink a
# stamp file that may well be root-owned from an earlier scheduled run.
FORCE=0
while [ $# -gt 0 ]; do
    case "$1" in
        --force) FORCE=1; shift ;;
        *) echo "usage: nas-update.sh [--force]" >&2; exit 2 ;;
    esac
done

log() { echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*" >> "$LOG_FILE"; }

write_status() {
    # $1=result ("ok"|"noop"|"failed")  $2=detail
    local result="$1"
    local detail
    detail=$(printf '%s' "$2" | sed 's/"/\\"/g')
    {
        cat > "$STATUS_FILE" <<EOF
{
  "result": "$result",
  "detail": "$detail",
  "deployed_commit": "${DEPLOYED:-}",
  "target_commit": "${TARGET:-}",
  "finished_at": "$(date -u '+%Y-%m-%dT%H:%M:%SZ')"
}
EOF
    } || log "status write failed (non-fatal)"
}

alert() {
    [ -n "$DEPLOY_ALERT_URL" ] || return 0
    curl -fsS --max-time 10 --data-urlencode "msg=$1" "$DEPLOY_ALERT_URL" >/dev/null 2>&1 || true
}

# Stop a run before anything is built: log the reason (plus any follow-up hint lines), mark
# the status failed and alert. The running stack is untouched and the stamp is not advanced.
abort_run() {
    local reason="$1"
    shift
    log "!!! $reason"
    local line
    for line in "$@"; do log "    $line"; done
    write_status failed "$reason"
    alert "Evertold auto-update stopped: $reason"
    exit 1
}

DEPLOYED=""
TARGET=""
on_error() {
    log "!!! auto-update FAILED at line $1 — deploy stamp left at '${DEPLOYED:-none}'; next run retries the build"
    write_status failed "auto-update FAILED at line $1 — stack still running ${DEPLOYED:-an unknown commit}"
    alert "Evertold auto-update FAILED at line $1 — stack still running ${DEPLOYED:-an unknown commit}; check $LOG_FILE"
}
trap 'on_error $LINENO' ERR

if ! mkdir "$LOCK_DIR" 2>/dev/null; then
    log "another auto-update run is already in progress — skipping this run"
    exit 0
fi
trap 'rmdir "$LOCK_DIR" 2>/dev/null || true' EXIT

# Read before any step that can fail, so an early failure still names the commit being served
# instead of "none". Under the lock, so a run that is just finishing cannot change it after.
if [ -f "$STAMP_FILE" ]; then
    DEPLOYED=$(cat "$STAMP_FILE")
fi

log "=== auto-update started ==="

# Probe the daemon once, before anything else, because the alternative is a wall of Go
# socket text attributed to whichever compose line happened to run first -- naming neither
# the cause nor the cure. Both routes into this script have reached the daemon-unreachable
# state before (a Task Scheduler entry under a normal DSM account, and `just nas-deploy`
# over ssh), so it says which one is wrong in words.
if ! $DOCKER info >/dev/null 2>&1; then
    if ! command -v "$DOCKER_BIN" >/dev/null 2>&1; then
        REASON="docker is not on PATH for $(id -un)"
    elif [ "$(id -u)" -eq 0 ]; then
        REASON="cannot reach the Docker daemon as root -- is Container Manager running?"
    else
        REASON="cannot reach the Docker daemon as $(id -un) -- /var/run/docker.sock is root-only on DSM and passwordless sudo for docker is not set up"
    fi
    abort_run "$REASON" \
        "fix: add a sudoers rule for the docker binary (docs/ops/UPDATE.md), or run this" \
        "script as root: sudo sh $REPO_DIR/scripts/nas-update.sh"
fi

cd "$REPO_DIR"

# Write only when the entry is missing. An unconditional --add appends a duplicate every run and
# needs the lock on ~/.gitconfig, which every updater scheduled under this account shares: two
# starting in the same minute failed the run before its fetch ("could not lock config file").
# Captured first, not piped into `grep -q`: grep exits at the first match, and with pipefail the
# SIGPIPE that gives git on a long list would read as "missing".
SAFE_DIRS=$(git config --global --get-all safe.directory || true)
if ! grep -qxF -- "$REPO_DIR" <<<"$SAFE_DIRS"; then
    log "marking repo as safe directory..."
    git config --global --add safe.directory "$REPO_DIR" 2>&1 | tee -a "$LOG_FILE"
fi

# This updater deploys by building the checkout. With EVERTOLD_IMAGE set, compose would tag
# that build with a release's registry name, and a later `docker compose pull` would swap it
# for an older release whose code predates the live schema. An install on a published image
# updates by hand instead (docs/ops/UPDATE.md). Exported value first, then .env, the same
# precedence prod-compose-args.sh uses.
PINNED_IMAGE="${EVERTOLD_IMAGE-}"
[ -n "$PINNED_IMAGE" ] || PINNED_IMAGE=$(dotenv_value "$REPO_DIR/.env" EVERTOLD_IMAGE)
if [ -n "$PINNED_IMAGE" ]; then
    abort_run "EVERTOLD_IMAGE is set ($PINNED_IMAGE): this install runs a published image, and the scheduled updater only builds from git" \
        "fix: update by hand (docs/ops/UPDATE.md), or blank EVERTOLD_IMAGE in $REPO_DIR/.env to build from git again"
fi

# Following the checkout means one `git switch <branch>` on the server re-points every route
# in -- the schedule, a Task Scheduler entry and `just nas-deploy` -- with no per-route env
# var to keep in sync (the family instance tracks a promoted branch, not `main`). Resolved
# only now: run as root on a clone owned by another account, git refuses with "dubious
# ownership" until the line above, and any silent fallback to `main` would ship unpromoted
# commits. A detached HEAD (a rollback's `git checkout <tag>`) stops the run loudly instead
# of being reset away by the next tick.
if [ -z "$DEPLOY_BRANCH" ] && ! DEPLOY_BRANCH=$(git symbolic-ref --short -q HEAD); then
    abort_run "the deploy clone is on a detached HEAD, so there is no branch to follow" \
        "fix: git -C $REPO_DIR switch <branch> (or set DEPLOY_BRANCH) -- docs/ops/UPDATE.md"
fi
log "deploy branch: $DEPLOY_BRANCH"

# This clone is a deploy artifact, never a source of truth, so it always hard-resets onto
# origin rather than `git merge --ff-only`. Two independent failure modes both stranded a
# real deploy this way before this became unconditional: `--ff-only` aborts forever once the
# deploy branch is rebased or force-pushed (local HEAD stops being an ancestor of origin), and
# separately it aborts on ANY local modification to a tracked file — even one with no bearing
# on history at all (a stray `chmod +x` from manual troubleshooting was enough) — with "Your
# local changes ... would be overwritten by merge". A hard reset is immune to both, and
# nothing in this clone is ever meant to survive past the commit it was built from anyway.
# --prune: a branch deleted upstream otherwise survives here as a remote-tracking ref forever,
# and the "origin has no branch" check below passes against that ghost -- the deploy clone
# then hard-resets onto whatever commit the deleted branch last pointed at (2026-12-22: a
# months-old test branch, deployed every tick of a night).
log "git fetch --prune origin..."
git fetch --prune origin 2>&1 | tee -a "$LOG_FILE"

if ! git rev-parse --verify -q "origin/$DEPLOY_BRANCH" >/dev/null; then
    abort_run "origin has no '$DEPLOY_BRANCH' branch to deploy" \
        "fix: git -C $REPO_DIR switch stable (the default; main follows every change) -- a branch deleted upstream lands here"
fi

# When this updater runs from the deploy clone (the normal install), the hard reset below
# rewrites its own scripts/ directory, and the next tick runs whatever nas-update.sh that tree
# holds. A tree from before the compose resolver carries an older updater with different
# defaults: on 2026-12-22 alternate ticks deployed two different branches, each version undoing
# the other. Checked against origin's tree *before* resetting, so the clone and the updater stay
# put. Skipped when this script lives outside $REPO_DIR, where the reset cannot replace it.
if [ "$(cd "$SCRIPT_DIR" && pwd -P)" = "$(pwd -P)/scripts" ] \
    && ! git cat-file -e "origin/$DEPLOY_BRANCH:scripts/prod-compose-args.sh" 2>/dev/null; then
    abort_run "origin/$DEPLOY_BRANCH predates scripts/prod-compose-args.sh, so this updater cannot deploy it" \
        "fix: git -C $REPO_DIR switch to a current branch (stable is the default, main follows every change) -- docs/ops/UPDATE.md"
fi

if ! git merge-base --is-ancestor HEAD "origin/$DEPLOY_BRANCH"; then
    log "HEAD $(git rev-parse --short HEAD) is not an ancestor of origin/$DEPLOY_BRANCH — history diverged"
    alert "Evertold deploy clone had diverged from origin/$DEPLOY_BRANCH (force-push or rebase) and was hard-reset"
fi
log "hard-resetting the deploy clone to origin/$DEPLOY_BRANCH..."
git reset --hard "origin/$DEPLOY_BRANCH" 2>&1 | tee -a "$LOG_FILE"

TARGET=$(git rev-parse HEAD)

# Explicit -f files: base + shared prod overlay + the ingress overlay EVERTOLD_INGRESS picks
# (scripts/prod-compose-args.sh). A bare `docker compose` would auto-merge
# docker-compose.override.yml and publish port 8081 on the LAN. The resolver runs
# unprivileged; only $DOCKER carries sudo. Resolved after the reset, not before the fetch:
# the overlays it names must exist in the tree compose reads, and a value only a newer
# commit's resolver knows must not abort the very run that would fetch that commit (that
# would strand the clone until someone pulls by hand). Its stderr names the bad value.
if ! COMPOSE_FILES=$(bash "$SCRIPT_DIR/prod-compose-args.sh" 2>>"$LOG_FILE"); then
    abort_run "EVERTOLD_INGRESS in .env is not a known ingress (see docs/ops/DEPLOY.md)" \
        "fix: set EVERTOLD_INGRESS in $REPO_DIR/.env to one that $SCRIPT_DIR/prod-compose-args.sh --list prints"
fi
COMPOSE="$DOCKER compose $COMPOSE_FILES"

if [ "$FORCE" -eq 1 ] && [ "$TARGET" = "$DEPLOYED" ]; then
    log "--force: rebuilding $TARGET even though it is already the deployed commit"
fi

if [ "$FORCE" -ne 1 ] && [ "$TARGET" = "$DEPLOYED" ]; then
    log "images already built from $TARGET — ensuring containers are running (no rebuild)"
    $COMPOSE up -d 2>&1 | tee -a "$LOG_FILE"
    write_status noop "no new commits"
    log "=== auto-update finished (no-op) ==="
    exit 0
fi

log "deploying $TARGET (last successful deploy: ${DEPLOYED:-none})"

# Single Dockerfile with layer caching (npm ci / uv sync stay cached when
# lockfiles are unchanged), so no separate base-image rebuild branch is needed.
log "docker compose up --build..."
$COMPOSE up -d --build 2>&1 | tee -a "$LOG_FILE"

# Health gate before stamping. A container that built but will not serve is a failed
# deploy, and the next run must retry it — so the stamp is only written after this passes.
#
# /api/health is not published to the LAN under the prod profile, so the probe runs inside
# the container ($HEALTH_URL is the in-container URL) rather than against the host. Probing
# the public hostname instead would test the tunnel, DNS and Cloudflare as well, and could
# not tell "the app is broken" apart from "the tunnel is" — the wrong signal for a gate
# whose job is deciding whether this build may be stamped.
#
# python, not curl: the app image is Debian slim + uv with nothing apt-installed, so it has
# no curl at all — which is exactly why docker-compose.yml's own healthcheck probes with
# urllib. A curl probe exits 127 ("not found") on every single poll, the redirect below
# hides the message, and the gate then fails a deploy whose container compose has already
# marked healthy (2026-08-18 incident).
HEALTH_PROBE=(python -c 'import sys, urllib.request; urllib.request.urlopen(sys.argv[1], timeout=5).read()' "$HEALTH_URL")

log "waiting for health check at $HEALTH_URL (in-container)..."
healthy=0
probe_out=""
for _ in $(seq 1 24); do
    if probe_out=$($COMPOSE exec -T app "${HEALTH_PROBE[@]}" 2>&1); then
        healthy=1
        break
    fi
    sleep 5
done

if [ "$healthy" -ne 1 ]; then
    log "!!! health check never passed after deploying $TARGET — stamp left at '${DEPLOYED:-none}'; next run retries the build"
    # Without this the only symptom of a broken probe (rather than a broken app) is silence,
    # which is how a missing `curl` cost two hours of NAS debugging.
    log "    last probe output: $(printf '%s' "${probe_out:-(none)}" | tr -s '[:space:]' ' ' | cut -c1-300)"
    write_status failed "health check never passed"
    alert "Evertold deploy of $TARGET built but never became healthy; stack still running ${DEPLOYED:-an unknown commit}"
    exit 1
fi

# Only now: every image built, every container recreated, and the app is answering.
echo "$TARGET" > "$STAMP_FILE"
DEPLOYED="$TARGET"
write_status ok "deployed $TARGET"

# Every build leaves the previous images dangling and old build cache behind, on the same
# disk as the journal database and its backups. Cleanup runs only here, after a healthy
# deploy, and a failure is logged without failing that deploy. Both commands are host-wide:
# they also cover other projects on this Docker host.
prune() { # $1=what is being pruned, rest=docker arguments
    local what="$1" out
    shift
    # The last line of either prune command's output is its reclaimed-space total.
    if out=$($DOCKER "$@" 2>&1); then
        log "pruned $what: $(printf '%s\n' "$out" | tail -n 1)"
    else
        log "pruning $what failed (non-fatal): $(printf '%s\n' "$out" | tail -n 1)"
    fi
}
prune "dangling images" image prune -f
# By last use, not by size: the build above just used the dependency and model layers, so
# they stay and a source-only rebuild remains cheap. `--keep-storage` is deprecated, and its
# replacements are missing from older Docker releases.
prune "build cache unused for 7 days" builder prune -f --filter until=168h

log "=== auto-update finished (deployed $TARGET) ==="
