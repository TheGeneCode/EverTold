#!/bin/bash
set -euo pipefail

REPO_DIR="/volume1/docker/evertold/repo"
LOG_FILE="/volume1/docker/evertold/update.log"
TIMESTAMP=$(date '+%Y-%m-%d %H:%M:%S')

# Explicit -f pair. A bare `docker compose` would auto-merge docker-compose.override.yml
# and publish port 8081 on the NAS's LAN address, quietly undoing tunnel-only.
COMPOSE="docker compose -f docker-compose.yml -f docker-compose.prod.yml"

log() { echo "[$TIMESTAMP] $*" >> "$LOG_FILE"; }

log "=== auto-update started ==="

cd "$REPO_DIR"

log "marking repo as safe directory..."
git config --global --add safe.directory "$REPO_DIR" 2>&1 | tee -a "$LOG_FILE"

log "git pull..."
PULL_OUT=$(git pull --ff-only 2>&1)
echo "$PULL_OUT" | tee -a "$LOG_FILE"

if echo "$PULL_OUT" | grep -q "Already up to date"; then
    log "no new commits — ensuring containers are running (no rebuild)"
    $COMPOSE up -d 2>&1 | tee -a "$LOG_FILE"
    log "=== auto-update finished (no-op) ==="
    exit 0
fi

# Single Dockerfile with layer caching (npm ci / uv sync stay cached when
# lockfiles are unchanged), so no separate base-image rebuild branch is needed.
log "docker compose up --build..."
$COMPOSE up -d --build 2>&1 | tee -a "$LOG_FILE"

log "=== auto-update finished ==="
