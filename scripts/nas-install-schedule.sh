#!/bin/sh
# Installs (or removes) a managed block in the system crontab (/etc/crontab, which has a user
# column; present on DSM and most Linux distributions) that runs scripts/nas-update.sh on a
# schedule. Paths derive from this script's own location. Run on the server as root:
#   sudo sh scripts/nas-install-schedule.sh [--interval "*/15 * * * *"] [--remove] [--dry-run]
#
# DSM major-version upgrades can rewrite /etc/crontab and silently drop the managed block —
# if scheduled updates stop, re-run this installer or switch to the Task Scheduler
# alternative this script prints at the end.
set -eu

INTERVAL="${INTERVAL:-*/15 * * * *}"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
SCRIPT="$SCRIPT_DIR/nas-update.sh"
LOG="$(dirname "$(dirname "$SCRIPT_DIR")")/update.log"
CRONTAB="/etc/crontab"

REMOVE=0
DRY_RUN=0

while [ $# -gt 0 ]; do
    case "$1" in
        --interval)
            if [ $# -lt 2 ]; then
                echo "Usage: nas-install-schedule.sh [--interval \"*/15 * * * *\"] [--remove] [--dry-run]" >&2
                exit 1
            fi
            INTERVAL="$2"
            shift 2
            ;;
        --remove)
            REMOVE=1
            shift
            ;;
        --dry-run)
            DRY_RUN=1
            shift
            ;;
        *)
            echo "Usage: nas-install-schedule.sh [--interval \"*/15 * * * *\"] [--remove] [--dry-run]" >&2
            exit 1
            ;;
    esac
done

BEGIN_MARKER="#== evertold-auto-update BEGIN (managed by scripts/nas-install-schedule.sh) =="
END_MARKER="#== evertold-auto-update END =="

# The system crontab has a user column: min hour dom mon dow user command. Real tabs, not
# spaces — DSM silently drops a space-separated line.
CRON_LINE=$(printf '%s\troot\t%s >> %s 2>&1' "$INTERVAL" "$SCRIPT" "$LOG")

build_block() {
    printf '%s\n%s\n%s\n' "$BEGIN_MARKER" "$CRON_LINE" "$END_MARKER"
}

if [ "$DRY_RUN" -eq 1 ]; then
    if [ "$REMOVE" -eq 1 ]; then
        echo "Would remove the managed block from $CRONTAB:"
    else
        echo "Would install/update the managed block in $CRONTAB:"
        build_block
    fi
    echo
    echo "Would reload crond with:"
    echo "  synoservice --restart crond || /usr/syno/sbin/synoservicectl --restart crond || service crond restart"
    exit 0
fi

if [ "$(id -u)" -ne 0 ]; then
    echo "nas-install-schedule.sh must be run as root (sudo sh scripts/nas-install-schedule.sh)" >&2
    exit 1
fi

if [ ! -x "$SCRIPT" ]; then
    echo "$SCRIPT is not executable — check it out with the repo's committed +x bit intact" >&2
    exit 1
fi

if [ ! -f "$CRONTAB" ]; then
    echo "$CRONTAB does not exist — this does not look like a system crontab (with a user column)" >&2
    exit 1
fi

cp "$CRONTAB" "$CRONTAB.evertold.bak"

TMP_CRONTAB=$(mktemp)
trap 'rm -f "$TMP_CRONTAB"' EXIT

# Strip any existing managed block first, so re-running is idempotent and --remove is exact.
# Matched on the fixed prefix only (not the full marker text as a sed pattern) — the marker
# contains "/" (in scripts/nas-install-schedule.sh) which would collide with sed's own /../
# delimiter if interpolated whole.
sed '/^#== evertold-auto-update BEGIN/,/^#== evertold-auto-update END/d' "$CRONTAB" > "$TMP_CRONTAB"

if [ "$REMOVE" -eq 0 ]; then
    build_block >> "$TMP_CRONTAB"
fi

# Write via temp file + mv so a half-written crontab is impossible.
mv "$TMP_CRONTAB" "$CRONTAB"
trap - EXIT

if [ "$REMOVE" -eq 1 ]; then
    echo "Removed the evertold-auto-update block from $CRONTAB (backup at $CRONTAB.evertold.bak)"
else
    echo "Installed the evertold-auto-update block in $CRONTAB (backup at $CRONTAB.evertold.bak):"
    build_block
fi

if synoservice --restart crond 2>/dev/null; then
    :
elif /usr/syno/sbin/synoservicectl --restart crond 2>/dev/null; then
    :
elif service crond restart 2>/dev/null; then
    :
else
    echo "warning: could not restart crond via synoservice, synoservicectl, or service — the block is installed either way and DSM will pick it up on reboot" >&2
fi

echo
echo "DSM Task Scheduler alternative (survives DSM upgrades that rewrite /etc/crontab):"
echo "  Control Panel -> Task Scheduler -> Create -> Scheduled Task -> User-defined script, run as root"
echo "  Command: $SCRIPT"
