#!/bin/sh
# Litestream has no status file of its own, so this asks it and writes one, on the same
# contract as restic-backup.sh. Runs every 15 minutes; the Steward's screen treats a
# generation timestamp older than EVERTOLD_BACKUP_LITESTREAM_STALE_MINUTES as a warning.
set -eu

STATUS_DIR=/data/backup-status
STATUS_FILE="$STATUS_DIR/litestream.json"
mkdir -p "$STATUS_DIR"
NOW=$(date -u +%Y-%m-%dT%H:%M:%SZ)

# The replica directory is mounted read-only here — this container only reports on it.
# `-mmin -60`, not GNU find's `-newermt`: this image is Alpine/BusyBox, whose find has no
# -newermt — it fails silently under `set -eu`'s command substitution and would make this
# report every healthy replica as stale.
if [ -d /backup/litestream/evertold ] \
   && [ -n "$(find /backup/litestream/evertold -type f -mmin -60 2>/dev/null | head -1)" ]; then
    OK=true; ERR=null
else
    OK=false; ERR='"no replica file has been written in the last hour"'
fi

NEWEST=$(find /backup/litestream/evertold -type f -exec stat -c '%Y' {} + 2>/dev/null | sort -n | tail -1)
if [ -n "${NEWEST:-}" ]; then
    LAST=$(date -u -d "@$NEWEST" +%Y-%m-%dT%H:%M:%SZ 2>/dev/null || echo "$NOW")
    BYTES=$(du -sb /backup/litestream/evertold 2>/dev/null | cut -f1)
else
    LAST=null; BYTES=0
fi

tmp="$STATUS_FILE.tmp"
cat > "$tmp" <<EOF
{
  "target": "litestream",
  "ok": $OK,
  "started_at": "$NOW",
  "finished_at": $( [ "$LAST" = "null" ] && echo null || echo "\"$LAST\"" ),
  "duration_seconds": 0,
  "repository": "/backup/litestream/evertold",
  "replica_bytes": ${BYTES:-0},
  "error": $ERR
}
EOF
mv "$tmp" "$STATUS_FILE"
