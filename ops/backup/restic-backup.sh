#!/bin/sh
# Daily encrypted snapshot of the whole data volume to the off-site repository.
#
# Snapshots /data (the live database, instance_id, logs, dev-mail) AND /backup/litestream
# (the replica). Including the replica matters: `restic backup` of a live WAL-mode SQLite
# file can capture a torn state, so the replica is what makes a restic-only restore — the
# dead-NAS case — actually valid. See docs/ops/BACKUPS.md.
#
# Cron calls this hourly with `--if-due`, which runs at most one successful backup per ~day.
# It exits 0 WITHOUT writing status when today's backup already succeeded, another run holds
# the lock, or a `rest:` backup host is unreachable (switched off). A skipped hour therefore
# leaves the last good `finished_at` in place, so the /admin/backups staleness judgement
# (backend/src/evertold/ops/backup_status.py, threshold EVERTOLD_BACKUP_RESTIC_STALE_HOURS)
# measures time since the last success. Manual runs (no flag) always run; the restore drill
# and docs/ops/BACKUPS.md §3 rely on that.
#
# Writes /data/backup-status/restic.json on every run that gets past those checks, success
# or failure. That file is the ONLY thing the Steward's screen reads, so it must be written
# even on the failure paths.
set -eu

# Test seams (backend/tests/test_ops_restic_backup.py points these at tmp_path).
# Production never sets them.
STATUS_DIR="${BACKUP_STATUS_DIR:-/data/backup-status}"
LOCK_FILE="${RESTIC_BACKUP_LOCK:-/tmp/restic-backup.lock}"
STATUS_FILE="$STATUS_DIR/restic.json"
# A successful snapshot younger than this means today's backup is done. 20h rather than
# 24h so the daily slot can drift earlier (host on at 08:00 after yesterday's 09:00 run),
# not only ever later.
DUE_AFTER_MINUTES=1200

IF_DUE=0
case "${1:-}" in
    --if-due) IF_DUE=1 ;;
    "") ;;
    *) echo "usage: restic-backup.sh [--if-due]" >&2; exit 2 ;;
esac

mkdir -p "$STATUS_DIR"

# One run at a time. flock (busybox applet) releases on process death, unlike a lock dir.
# Hourly runs give way silently; a manual run waits its turn (the restore drill's
# backup container has the same hourly crontab and must not fail on contention).
if command -v flock >/dev/null 2>&1; then
    exec 9>"$LOCK_FILE"
    if [ "$IF_DUE" = 1 ]; then
        flock -n 9 || exit 0
    else
        flock 9
    fi
fi

if [ "$IF_DUE" = 1 ]; then
    if [ -f "$STATUS_FILE" ] && grep -q '"ok": true' "$STATUS_FILE" \
        && [ -n "$(find "$STATUS_FILE" -mmin -"$DUE_AFTER_MINUTES")" ]; then
        exit 0
    fi
    # rest-server on a machine that is switched off: skip quietly, keep the last status.
    # Only resolve/refused/timeout count as "off"; anything else (TLS error, odd proxy)
    # falls through to restic so a real misconfiguration still reports ok:false.
    # Credentials are stripped: any HTTP answer, even 401, proves the host is up, and the
    # password must not appear in curl's argv.
    case "${RESTIC_REPOSITORY:-}" in
        rest:*)
            probe_url=$(printf '%s' "${RESTIC_REPOSITORY#rest:}" | sed 's#//[^/@]*@#//#')
            rc=0
            curl -s -o /dev/null --max-time 10 "$probe_url" || rc=$?
            case "$rc" in
                6|7|28)
                    echo "restic backup skipped: backup host not reachable (curl exit $rc); will try again next hour"
                    exit 0
                    ;;
            esac
            ;;
    esac
fi

# Taken after the skip checks so started_at/duration_seconds describe the real run.
# write_status reads both only when called, which is always after this point.
STARTED=$(date -u +%Y-%m-%dT%H:%M:%SZ)
START_EPOCH=$(date +%s)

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
