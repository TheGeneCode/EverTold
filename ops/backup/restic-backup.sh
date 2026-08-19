#!/bin/sh
# Nightly encrypted snapshot of the whole data volume to the off-site repository.
#
# Snapshots /data (the live database, instance_id, logs, dev-mail) AND /backup/litestream
# (the replica). Including the replica matters: `restic backup` of a live WAL-mode SQLite
# file can capture a torn state, so the replica is what makes a restic-only restore — the
# dead-NAS case — actually valid. See docs/ops/BACKUPS.md.
#
# Writes /data/backup-status/restic.json on every run, success or failure. That file is the
# ONLY thing the Steward's screen reads, so it must be written even on the failure paths.
set -eu

STATUS_DIR=/data/backup-status
STATUS_FILE="$STATUS_DIR/restic.json"
STARTED=$(date -u +%Y-%m-%dT%H:%M:%SZ)
START_EPOCH=$(date +%s)

mkdir -p "$STATUS_DIR"

write_status() {
    ok=$1; error=$2; snapshot=$3
    finished=$(date -u +%Y-%m-%dT%H:%M:%SZ)
    duration=$(( $(date +%s) - START_EPOCH ))
    # Write-then-move so the API never reads a half-written file (same reason
    # backend/src/evertold/instance.py does it).
    tmp="$STATUS_FILE.tmp"
    cat > "$tmp" <<EOF
{
  "target": "restic",
  "ok": $ok,
  "started_at": "$STARTED",
  "finished_at": "$finished",
  "duration_seconds": $duration,
  "repository": "${RESTIC_REPOSITORY_LABEL:-restic}",
  "snapshot_id": $snapshot,
  "error": $error
}
EOF
    mv "$tmp" "$STATUS_FILE"
}

fail() {
    echo "restic backup FAILED: $1" >&2
    # Escape quotes so a restic error message containing one cannot produce invalid JSON.
    escaped=$(printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g')
    write_status false "\"$escaped\"" null
    exit 1
}

# `cat` rather than an env var so the password never appears in `docker inspect` or `ps`.
export RESTIC_PASSWORD_FILE=/run/secrets/restic-password

# init is idempotent-by-failure: a repo that already exists exits non-zero, which is fine.
restic snapshots >/dev/null 2>&1 || restic init || fail "could not open or create the repository"

# Off-site backup storage is for memories. pre-migration copies and checkpoints are both
# locally-reproducible operational artifacts, and paying to replicate a test fixture offsite
# forever is the kind of quiet cost that is never noticed until the bill.
restic backup /data /backup/litestream \
    --tag evertold \
    --exclude '/data/backup-status' \
    --exclude '/data/logs' \
    --exclude '/data/dev-mail' \
    --exclude '/data/pre-migration' \
    --exclude '/data/checkpoints' \
    || fail "restic backup returned non-zero"

# Retention. `forget` marks snapshots unreachable, `--prune` reclaims the space. The window
# is deliberately long at the low-frequency end: the failure this guards against is nobody
# noticing corruption for months, which a 7-day-only policy cannot survive.
restic forget \
    --tag evertold \
    --keep-daily 7 --keep-weekly 5 --keep-monthly 12 --keep-yearly 3 \
    --prune \
    || fail "restic forget/prune returned non-zero"

restic check --read-data-subset=5% || fail "restic check found a damaged repository"

SNAPSHOT=$(restic snapshots --latest 1 --json | sed -n 's/.*"short_id":"\([^"]*\)".*/\1/p' | head -1)
write_status true null "\"${SNAPSHOT:-unknown}\""
echo "restic backup OK (snapshot ${SNAPSHOT:-unknown})"
