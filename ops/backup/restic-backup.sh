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
# even on the failure paths — and its `error` carries restic's own reason, not just which
# step failed, because a generic "could not open the repository" sends the Steward hunting.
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
# The host name recorded in every snapshot, whichever container took it.
SNAPSHOT_HOST=evertold

IF_DUE=0
case "${1:-}" in
    --if-due) IF_DUE=1 ;;
    "") ;;
    *) echo "usage: restic-backup.sh [--if-due]" >&2; exit 2 ;;
esac

mkdir -p "$STATUS_DIR"

# fd 3 = the real stdout, so run_restic can capture restic's stderr while its normal output
# still reaches the cron log.
exec 3>&1

write_status() {
    ok=$1; error=$2; snapshot=$3
    finished=$(date -u +%Y-%m-%dT%H:%M:%SZ)
    # Defaults cover a failure before the run proper starts (a malformed repository URL).
    duration=$(( $(date +%s) - ${START_EPOCH:-$(date +%s)} ))
    # Write-then-move so the API never reads a half-written file (same reason
    # backend/src/evertold/instance.py does it).
    tmp="$STATUS_FILE.tmp"
    cat > "$tmp" <<EOF
{
  "target": "restic",
  "ok": $ok,
  "started_at": "${STARTED:-$finished}",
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

# Strip URL credentials: everything from `//` to the LAST `@`. Greedy on purpose — a
# password containing `@` must not leave its tail behind (the host part never holds `@`).
strip_credentials() {
    printf '%s' "$1" | sed 's#//.*@#//#'
}

# One line of restic's stderr for the status file: its `Fatal:` line if any, else the last
# non-empty line. Control characters would break the hand-written JSON, and restic already
# masks URL passwords as `***`; the sed is a second guard because the Steward screen shows it.
summarize() {
    printf '%s\n' "$1" | tr -d '\r' | tr '\t' ' ' | sed 's#//[^ "]*@#//#g' \
        | awk 'NF { last = $0 } /^Fatal:/ && !f { f = $0 } END { print (f ? f : last) }' \
        | cut -c1-300
}

# run_restic "<what failed>" <restic args...>: stdout flows to the log; stderr is echoed to
# the log too and, on failure, its summary becomes the status `error`.
run_restic() {
    what=$1; shift
    rc=0
    err=$(restic "$@" 2>&1 >&3) || rc=$?
    [ -z "$err" ] || printf '%s\n' "$err" >&2
    [ "$rc" = 0 ] || fail "$what: $(summarize "$err")"
}

# A `rest:` URL whose password holds a URL delimiter parses to the wrong host (`#` starts a
# fragment, `@` ends the credentials early), so restic retries an unresolvable name for
# ~15 minutes before failing with nothing pointing at the password. Name it instead. Runs
# before the hourly reachability probe, which would otherwise read that bad host as
# "switched off" and skip silently every hour.
check_repository_url() {
    case "${RESTIC_REPOSITORY:-}" in
        rest:*@*)
            creds=$(printf '%s' "$RESTIC_REPOSITORY" | sed 's#^rest:[A-Za-z]*://##; s#\(.*\)@.*#\1#')
            case "$creds" in
                *[@#/?\ ]*)
                    fail "the password in RESTIC_REPOSITORY contains @ # / ? or a space; use letters and numbers only, or percent-encode those characters (docs/ops/BACKUPS.md)"
                    ;;
            esac
            ;;
    esac
}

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
fi

check_repository_url

if [ "$IF_DUE" = 1 ]; then
    # rest-server on a machine that is switched off: skip quietly, keep the last status.
    # Only resolve/refused/timeout count as "off"; anything else (TLS error, odd proxy)
    # falls through to restic so a real misconfiguration still reports ok:false.
    # Credentials are stripped: any HTTP answer, even 401, proves the host is up, and the
    # password must not appear in curl's argv.
    case "${RESTIC_REPOSITORY:-}" in
        rest:*)
            probe_url=$(strip_credentials "${RESTIC_REPOSITORY#rest:}")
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
STARTED=$(date -u +%Y-%m-%dT%H:%M:%SZ)
START_EPOCH=$(date +%s)

# `cat` rather than an env var so the password never appears in `docker inspect` or `ps`.
export RESTIC_PASSWORD_FILE=/run/secrets/restic-password

# Exit 10 = "repository does not exist" (restic >= 0.17; the image ships newer): only then
# init. Any other failure (wrong password, unreachable, bad credentials) must NOT fall
# through to init, whose "already exists" would bury the real reason.
#
# --no-lock: a locking `cat` exits 11 on a leftover exclusive lock, before `unlock` below.
rc=0
open_err=$(restic cat config --no-lock 2>&1 >/dev/null) || rc=$?
case "$rc" in
    0) ;;
    10) run_restic "could not create the repository" init ;;
    *)
        printf '%s\n' "$open_err" >&2
        fail "could not open the repository: $(summarize "$open_err")"
        ;;
esac

# A run killed during forget/prune or check (host switched off, out of memory) leaves an
# exclusive lock that fails every later run. Plain `unlock` removes only stale locks: older
# than 30 minutes, or from this host by a process that has exited. A live restic keeps
# refreshing its lock, so this is safe beside another writer (the restore drill's sidecar).
# Never add --remove-all, which would take live locks too.
run_restic "could not remove stale locks" unlock

# Off-site backup storage is for memories. pre-migration copies and checkpoints are both
# locally-reproducible operational artifacts, and paying to replicate a test fixture offsite
# forever is the kind of quiet cost that is never noticed until the bill.
#
# --host is fixed because the default is the container's random hostname, which changes on
# every recreate; restic would then treat each container as a different machine.
run_restic "restic backup failed" backup /data /backup/litestream \
    --host "$SNAPSHOT_HOST" \
    --tag evertold \
    --exclude '/data/backup-status' \
    --exclude '/data/logs' \
    --exclude '/data/dev-mail' \
    --exclude '/data/pre-migration' \
    --exclude '/data/checkpoints'

# Retention. `forget` marks snapshots unreachable, `--prune` reclaims the space. The window
# is deliberately long at the low-frequency end: the failure this guards against is nobody
# noticing corruption for months, which a 7-day-only policy cannot survive.
#
# --group-by tags: the keep rules count within a group, and the default grouping (host,
# paths) would keep the last snapshots of every retired host forever. Repositories older
# than the fixed --host above hold such snapshots.
run_restic "restic forget/prune failed" forget \
    --tag evertold --group-by tags \
    --keep-daily 7 --keep-weekly 5 --keep-monthly 12 --keep-yearly 3 \
    --prune

run_restic "restic check failed" check --read-data-subset=5%

# --latest is per host and paths, so without the host filter this lists retired hosts too.
SNAPSHOT=$(restic snapshots --host "$SNAPSHOT_HOST" --tag evertold --latest 1 --json | sed -n 's/.*"short_id":"\([^"]*\)".*/\1/p' | head -1)
write_status true null "\"${SNAPSHOT:-unknown}\""
echo "restic backup OK (snapshot ${SNAPSHOT:-unknown})"
