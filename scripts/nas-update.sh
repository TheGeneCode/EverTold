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
# A build can run past the next scheduled tick; without a lock two overlapping runs would
# both read the stamp before either writes it and both fire `docker compose up -d --build`.
# `mkdir` is used rather than `flock` — it needs no external binary and is atomic on every
# POSIX filesystem, so it works whether or not DSM's userland ships util-linux's flock(1).
# Tradeoff: a `kill -9` (e.g. a NAS reboot mid-build) can strand this directory, blocking
# future runs until it is removed by hand (`rmdir $LOCK_DIR`) — see docs/ops/UPDATE.md.
LOCK_DIR="${LOCK_DIR:-/volume1/docker/evertold/.nas-update.lock}"
DEPLOY_BRANCH="${DEPLOY_BRANCH:-main}"
HEALTH_URL="${HEALTH_URL:-http://localhost:8000/api/health}"
# Unset means the feature is off, not broken (same convention as ops/backup/uptime-ping.sh).
DEPLOY_ALERT_URL="${DEPLOY_ALERT_URL:-}"

# Explicit -f pair. A bare `docker compose` would auto-merge docker-compose.override.yml
# and publish port 8081 on the NAS's LAN address, quietly undoing tunnel-only.
COMPOSE="docker compose -f docker-compose.yml -f docker-compose.prod.yml"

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

log "=== auto-update started ==="

cd "$REPO_DIR"

log "marking repo as safe directory..."
git config --global --add safe.directory "$REPO_DIR" 2>&1 | tee -a "$LOG_FILE"

# This clone is a deploy artifact, never a source of truth. `git pull --ff-only` aborts
# forever once the deploy branch is rebased or force-pushed: the local HEAD stops being an
# ancestor of origin, every run says "Not possible to fast-forward", and the stack keeps
# serving the last-built image. Fetch, fast-forward when we legitimately can, hard-reset
# onto origin when we cannot.
log "git fetch origin..."
git fetch origin 2>&1 | tee -a "$LOG_FILE"

if git merge-base --is-ancestor HEAD "origin/$DEPLOY_BRANCH"; then
    git merge --ff-only "origin/$DEPLOY_BRANCH" 2>&1 | tee -a "$LOG_FILE"
else
    log "HEAD $(git rev-parse --short HEAD) is not an ancestor of origin/$DEPLOY_BRANCH — history diverged; hard-resetting the deploy clone"
    alert "Evertold deploy clone had diverged from origin/$DEPLOY_BRANCH (force-push or rebase) and was hard-reset"
    git reset --hard "origin/$DEPLOY_BRANCH" 2>&1 | tee -a "$LOG_FILE"
fi

TARGET=$(git rev-parse HEAD)
if [ -f "$STAMP_FILE" ]; then
    DEPLOYED=$(cat "$STAMP_FILE")
fi

if [ "$TARGET" = "$DEPLOYED" ]; then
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
# /api/health is not published to the LAN under the prod profile, so curl runs inside the
# container ($HEALTH_URL is the in-container URL) rather than against the host.
log "waiting for health check at $HEALTH_URL (in-container)..."
healthy=0
for _ in $(seq 1 24); do
    if $COMPOSE exec -T app curl -fsS --max-time 5 "$HEALTH_URL" >/dev/null 2>&1; then
        healthy=1
        break
    fi
    sleep 5
done

if [ "$healthy" -ne 1 ]; then
    log "!!! health check never passed after deploying $TARGET — stamp left at '${DEPLOYED:-none}'; next run retries the build"
    write_status failed "health check never passed"
    alert "Evertold deploy of $TARGET built but never became healthy; stack still running ${DEPLOYED:-an unknown commit}"
    exit 1
fi

# Only now: every image built, every container recreated, and the app is answering.
echo "$TARGET" > "$STAMP_FILE"
write_status ok "deployed $TARGET"
log "=== auto-update finished (deployed $TARGET) ==="
