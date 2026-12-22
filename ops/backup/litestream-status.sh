#!/bin/sh
# Litestream has no status file of its own, so this reads the filesystem and writes one, on the
# same contract as restic-backup.sh. Runs every 15 minutes (ops/backup/crontab).
#
# The question is "has every database change reached the replica?", not "was the replica
# written recently?". Litestream writes nothing while the database is idle, so a recency check
# raised a red banner on a healthy replica after one quiet afternoon.
#
#   caught up  -> ok:true,  finished_at = now (verified in sync now). The screen's age is then
#                 time since the last good check, so a dead poller still goes stale.
#   behind     -> ok:false, finished_at = newest replica file (the last copy).
#
# Last write = the -wal file's mtime when it exists (every transaction lands there), else the db
# file's. Not max(db, wal): a passive checkpoint rewrites the db file after replication with no
# new data, which would read as lag on an idle, healthy database.
# LAG_GRACE (300s) covers same-second mtimes and a checkpoint/truncate shortly after a copy;
# Litestream itself syncs every second, so 5 minutes behind is already a real failure.
# RECHECK: the first write after a long idle can land in the second before Litestream's next
# sync. One short pause and a second look keeps that from reading as a stopped replicator.
#
# BusyBox (Alpine): only `stat -c %Y`, `find -type f`, `date -d @N`. No GNU-only find flags
# (time-string comparisons, -printf): an unsupported flag fails silently inside $(...) under
# set -eu and would report every replica wrong forever.
set -eu

STATUS_DIR="${BACKUP_STATUS_DIR:-/data/backup-status}"
DB="${LITESTREAM_DB_PATH:-/data/evertold.db}"
# Mounted read-only here: this container only reports on the replica.
REPLICA="${LITESTREAM_REPLICA_DIR:-/backup/litestream/evertold}"
GRACE="${LITESTREAM_LAG_GRACE_SECONDS:-300}"
RECHECK="${LITESTREAM_RECHECK_SECONDS:-5}"
STATUS_FILE="$STATUS_DIR/litestream.json"
mkdir -p "$STATUS_DIR"

iso() { date -u -d "@$1" +%Y-%m-%dT%H:%M:%SZ; }

newest_replica() {
    # The guard matters: a bare find on a missing dir under set -e inside $(...) is the
    # silent-failure trap described above.
    [ -d "$REPLICA" ] || return 0
    find "$REPLICA" -type f -exec stat -c '%Y' {} + 2>/dev/null | sort -n | tail -1
}

last_write() {
    if [ -f "$DB-wal" ]; then
        stat -c '%Y' "$DB-wal"
    elif [ -f "$DB" ]; then
        stat -c '%Y' "$DB"
    fi
}

behind() {
    [ -n "$REP" ] && [ -n "$WRITE" ] && [ "$WRITE" -gt $((REP + GRACE)) ]
}

STARTED=$(iso "$(date -u +%s)")
REP=$(newest_replica)
WRITE=$(last_write)
if behind && [ "$RECHECK" -gt 0 ]; then
    sleep "$RECHECK"
    REP=$(newest_replica)
    WRITE=$(last_write)
fi

if [ -z "$REP" ]; then
    OK=false; LAST=null
    ERR='"no replica file has been written yet"'
elif [ -z "$WRITE" ]; then
    OK=false; LAST="\"$(iso "$REP")\""
    ERR='"the database file is missing, so the copy cannot be checked against it"'
elif behind; then
    OK=false; LAST="\"$(iso "$REP")\""
    ERR="\"the database changed at $(iso "$WRITE") but the newest copy is from $(iso "$REP")\""
else
    OK=true; LAST="\"$(iso "$(date -u +%s)")\""; ERR=null
fi

if [ -d "$REPLICA" ]; then
    BYTES=$(du -sb "$REPLICA" 2>/dev/null | cut -f1)
else
    BYTES=0
fi

tmp="$STATUS_FILE.tmp"
cat > "$tmp" <<EOF
{
  "target": "litestream",
  "ok": $OK,
  "started_at": "$STARTED",
  "finished_at": $LAST,
  "duration_seconds": 0,
  "repository": "$REPLICA",
  "replica_bytes": ${BYTES:-0},
  "error": $ERR
}
EOF
mv "$tmp" "$STATUS_FILE"
