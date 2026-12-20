#!/usr/bin/env bash
# THE phase-12 acceptance test: prove a backup turns back into the family's memories.
#
# Runs entirely inside an isolated compose project (-p evertold-drill) against a scratch
# directory under /tmp, so it cannot touch ./data. That isolation is checked, not assumed —
# see the guard below. Run it quarterly; see docs/ops/RESTORE-DRILL.md.
#
#   scripts/restore-drill.sh --from restic       # the dead-NAS path; this is the acceptance bar
#   scripts/restore-drill.sh --from litestream   # the fast-recovery path
#
# Env overrides (mostly for debugging a failed run): DRILL_DIR, DRILL_PORT.
set -euo pipefail
cd "$(dirname "$0")/.."
REPO_ROOT="$(pwd)"

# --- 1. Parse args -----------------------------------------------------------------------

FROM=""
KEEP=0

usage() {
    cat >&2 <<'USAGE'
Usage: scripts/restore-drill.sh --from litestream|restic [--keep]

  --from litestream|restic   Required. Which backup engine to restore from — the two
                              paths are genuinely different and both must work.
  --keep                     Leave the scratch directory (and the compose project up)
                              for inspection instead of tearing it down.
USAGE
}

while [ $# -gt 0 ]; do
    case "$1" in
        --from)
            FROM="${2:-}"
            shift 2
            ;;
        --keep)
            KEEP=1
            shift
            ;;
        -h | --help)
            usage
            exit 0
            ;;
        *)
            echo "Unknown argument: $1" >&2
            usage
            exit 1
            ;;
    esac
done

case "$FROM" in
    litestream | restic) ;;
    *)
        echo "REFUSING: --from litestream|restic is required (got '${FROM}')." >&2
        usage
        exit 1
        ;;
esac

# --- 2. Isolation guard --------------------------------------------------------------------
# The reason this drill is safe to run against a live NAS: it is checked, not assumed.

REPO_DATA_DIR="$REPO_ROOT/data"

if [ -n "${DRILL_DIR:-}" ]; then
    mkdir -p "$DRILL_DIR"
else
    DRILL_DIR="$(mktemp -d "${TMPDIR:-/tmp}/evertold-drill.XXXXXX")"
fi
DRILL_DIR="$(cd "$DRILL_DIR" && pwd)"

case "$DRILL_DIR" in
    "$REPO_DATA_DIR" | "$REPO_DATA_DIR"/*)
        echo "REFUSING: DRILL_DIR ($DRILL_DIR) resolves under the repo's data/ ($REPO_DATA_DIR)." >&2
        echo "This drill destroys everything under its scratch dir on purpose — it must never" >&2
        echo "be the repo's live data directory. Unset DRILL_DIR or point it elsewhere." >&2
        exit 1
        ;;
esac

PROJECT="evertold-drill"
if [ "${COMPOSE_PROJECT_NAME:-$PROJECT}" != "$PROJECT" ]; then
    echo "REFUSING: compose project must be '$PROJECT', not '${COMPOSE_PROJECT_NAME}'." >&2
    exit 1
fi

# Docker Desktop on Windows wants bind-mount sources in Windows form; Git Bash's `pwd -W`
# gives that, and is a no-op (fails harmlessly, falls through) on a real POSIX host.
winpath() {
    if (cd "$1" 2>/dev/null && pwd -W) >/dev/null 2>&1; then
        (cd "$1" && pwd -W)
    else
        printf '%s' "$1"
    fi
}

DRILL_PORT="${DRILL_PORT:-18098}"
mkdir -p "$DRILL_DIR/data" "$DRILL_DIR/litestream-replica" "$DRILL_DIR/restic-repo" "$DRILL_DIR/artifacts"
printf 'drill-only-restic-password\n' >"$DRILL_DIR/restic-password"

DRILL_DIR_DOCKER="$(winpath "$DRILL_DIR")"

cat >"$DRILL_DIR/compose.env" <<ENVEOF
LITESTREAM_REPLICA_PATH=${DRILL_DIR_DOCKER}/litestream-replica
# A fixed container-internal path, deliberately NOT the host path directly: RESTIC_REPOSITORY
# is just a string restic treats as a local filesystem path on ITS OWN (container) side, and
# without a real mount backing it, restic happily creates a "repository" inside the backup
# container's own ephemeral layer -- which then vanishes the moment that container is
# recreated (exactly what step 6's DESTROY does). DRILL_RESTIC_REPO_HOST below is what
# actually persists it on the host, bind-mounted to this same path by the override.
RESTIC_REPOSITORY=/restic-repo
DRILL_RESTIC_REPO_HOST=${DRILL_DIR_DOCKER}/restic-repo
RESTIC_REPOSITORY_LABEL=drill
RESTIC_PASSWORD_FILE=${DRILL_DIR_DOCKER}/restic-password
EVERTOLD_INSTANCE_TIMEZONE=UTC
DRILL_PORT=${DRILL_PORT}
ENVEOF

# Fully redeclares each service's `volumes:` (rather than relying on Compose's by-target
# merge) so the drill's `/data` mapping cannot end up appended alongside the base file's
# `./data`, which would be a duplicate-mount error at best and a live-data mount at worst.
#
# `/data` is a Docker-managed NAMED volume, not a host bind mount, deliberately: SQLite WAL
# mode needs a working shared-memory (-shm) file, and Docker Desktop's Windows bind-mount
# path does not reliably support that -- litestream failed every sync with "ensure wal
# exists: disk I/O error" against a bind-mounted /data on this host. A named volume lives
# inside Docker's own (Linux) storage regardless of host OS, which sidesteps the problem
# entirely. litestream-replica/restic-repo stay as host bind mounts: they hold plain files
# with no SQLite locking involved, and a human may want to look at them after a failure.
cat >"$DRILL_DIR/compose.override.yml" <<'OVERRIDEEOF'
services:
  app:
    ports:
      - "${DRILL_PORT}:8000"
    volumes:
      - drill_data:/data
    environment:
      # Not EVERTOLD_DEV_SEED: the drill authenticates via a minted journaler claim link
      # (see the search-check fixture below), and dev-seed's fixture is only idempotent
      # per boot within the SAME database -- it would mint a second dev Steward/journal on
      # the post-restore boot (the first one didn't survive demo_seed's own reset), which
      # is exactly the kind of drift this drill exists to catch and would be a false FAIL.
      # Cadence/mail/digest similarly disabled: their schedulers fire on a timer (cadence
      # immediately at boot) independent of backup/restore and would mutate the database
      # out from under the manifest for reasons that have nothing to do with the drill.
      EVERTOLD_PUBLIC_BASE_URL: http://localhost:${DRILL_PORT}
      EVERTOLD_CADENCE_ENABLED: "false"
      EVERTOLD_MAIL_ENABLED: "false"
      # Plain http://localhost, like dev-api-lan: a Secure session cookie would be set but
      # then withheld by any well-behaved HTTP client (including curl) on every later plain
      # request, which is exactly what made the HTTP search-check 401 here.
      EVERTOLD_COOKIE_SECURE: "0"
  litestream:
    volumes:
      - ./ops/litestream.yml:/etc/litestream.yml:ro
      - drill_data:/data
      - ${LITESTREAM_REPLICA_PATH}:/backup/litestream
  backup:
    volumes:
      - ./ops/backup/crontab:/etc/crontabs/root:ro
      - drill_data:/data
      - ${LITESTREAM_REPLICA_PATH}:/backup/litestream:ro
      - ${RESTIC_PASSWORD_FILE}:/run/secrets/restic-password:ro
      - ${DRILL_RESTIC_REPO_HOST}:/restic-repo
volumes:
  drill_data:
OVERRIDEEOF

# The app's env_file: .env is unconditional; guarantee it exists, same as compose-smoke.sh.
# EVERTOLD_DEV_SEED and EVERTOLD_PUBLIC_BASE_URL above always win over whatever is in it.
cp -n .env.example .env 2>/dev/null || true

# The compose/env-file arguments below are host-side paths, so they need the Windows form
# too (plain path-conversion doesn't help Docker understand /tmp/... on Windows) -- unlike
# the container-side /data/... arguments used further down, which must stay POSIX-literal
# for the container to see them.
# The drill deliberately loads no ingress overlay (base + prod + drill override), so it needs
# no ingress secret and can never open a way in.
COMPOSE=(docker compose -p "$PROJECT" -f docker-compose.yml -f docker-compose.prod.yml -f "$DRILL_DIR_DOCKER/compose.override.yml" --env-file "$DRILL_DIR_DOCKER/compose.env")

# Git Bash on Windows otherwise rewrites container-side absolute paths (e.g. /data/...) in
# command arguments into host Windows paths before they ever reach `docker`. Scoped to just
# `dc` (every docker/compose invocation below uses it, never a bare "${COMPOSE[@]}") rather
# than exported process-wide: curl also runs in this script, and disabling path conversion
# for curl's *own* host-side cookie-jar arguments silently broke cookie persistence (curl.exe
# needs the conversion Git Bash normally does for it). No-op on a real POSIX host either way.
dc() {
    MSYS_NO_PATHCONV=1 MSYS2_ARG_CONV_EXCL="*" "${COMPOSE[@]}" "$@"
}

# --- Cleanup -------------------------------------------------------------------------------

cleanup() {
    if [ "$KEEP" = "1" ]; then
        echo "--keep set: leaving $DRILL_DIR and the compose project up for inspection."
        echo "Tear down later with: docker compose -p $PROJECT down -v --remove-orphans"
        return
    fi
    dc down -v --remove-orphans >/dev/null 2>&1 || true
    rm -rf "$DRILL_DIR"
}
trap cleanup EXIT

wait_for_health() {
    for _ in $(seq 1 60); do
        if body=$(curl -fsS "http://localhost:${DRILL_PORT}/api/health" 2>/dev/null); then
            echo "$body"
            return 0
        fi
        sleep 2
    done
    return 1
}

CHECK_NAMES=()
CHECK_RESULTS=()
CHECK_DETAILS=()
record() {
    CHECK_NAMES+=("$1")
    CHECK_RESULTS+=("$2")
    CHECK_DETAILS+=("$3")
}

json_field() {
    # json_field <file> <key> -- crude but dependency-free extraction of a flat string field.
    grep -o "\"$2\"[[:space:]]*:[[:space:]]*\"[^\"]*\"" "$1" | head -1 | sed -E 's/.*:[[:space:]]*"([^"]*)"/\1/'
}

# --- 3. Seed ---------------------------------------------------------------------------

echo "== Seeding a fresh instance in $DRILL_DIR (compose project $PROJECT) =="
dc build app litestream backup
# app only, first: demo_seed --force below wipes and recreates evertold.db as a new file
# (rename-away-and-replace, not an in-place edit -- see demo_seed/reset.py). litestream
# watching that path *while* the swap happens left it permanently stuck retrying "ensure wal
# exists: disk I/O error" (confirmed against this exact image/host) because it never
# recovers from the file being replaced out from under it. Real production data is never
# wholesale file-swapped like this -- only demo_seed's dev-convenience reset does -- so the
# fix is ordering: let the swap happen before litestream/backup ever start watching.
dc up -d app
if ! wait_for_health >/dev/null; then
    echo "REFUSING: the seed instance never became healthy. See:" >&2
    echo "  docker compose -p $PROJECT logs app" >&2
    exit 1
fi

# --force: the app's own entrypoint has already migrated a fresh (empty) database by the
# time this runs, so it has no .demo-seed marker and demo_seed would otherwise refuse it.
dc exec -T -u evertold app python -m evertold.demo_seed --force

dc up -d litestream backup
sleep 3 # let litestream open the now-stable file before anything starts writing to it again

# --- 4. Write the manifest, and copy it (plus a search-check fixture) out ------------------

dc exec -T -u evertold app python -m evertold.ops.manifest write /data/drill-manifest.json

# A claim link for the journal that owns one of the manifest's sampled entries, so the HTTP
# verify pass (step 9) can sign in and prove the search index over *that* entry really came
# back — not just that some row with a matching hash exists.
dc exec -T -u evertold app python - <<'PY'
import json
from pathlib import Path

from evertold import db
from evertold.auth.links import issue_link
from evertold.models import Entry, Journal, LinkPurpose, Person
from evertold.ops.manifest import read_manifest

manifest = read_manifest(Path("/data/drill-manifest.json"))
sample_id = manifest.sample[0].id

with db.session_scope() as session:
    entry = session.get(Entry, sample_id)
    journal = session.get(Journal, entry.journal_id)
    journaler = session.get(Person, journal.journaler_person_id)
    words = [w.strip(".,!?\"'") for w in (entry.body or "").split()]
    candidates = [w for w in words if len(w) >= 5]
    term = candidates[0] if candidates else (entry.title or entry.id)
    issued = issue_link(session, person=journaler, purpose=LinkPurpose.claim, created_by=journaler)
    Path("/data/drill-search-check.json").write_text(
        json.dumps({"entry_id": entry.id, "term": term, "claim_url": issued.url})
    )
    print(f"search-check fixture: entry={entry.id} term={term!r}")
PY

# Re-written after the fixture: the manifest must be the LAST word on what the database
# contains, including the fixture's own link_token row -- otherwise verify() would flag that
# row as unexpected drift after every single restore, which is not a real fault.
dc exec -T -u evertold app python -m evertold.ops.manifest write /data/drill-manifest.json

# /data is a named volume (not a host path), so getting these out means `compose cp` against
# the running container rather than a plain host `cp`.
dc cp app:/data/drill-manifest.json "${DRILL_DIR_DOCKER}/artifacts/drill-manifest.json"
dc cp app:/data/drill-search-check.json "${DRILL_DIR_DOCKER}/artifacts/drill-search-check.json"

# --- 5. Back up --------------------------------------------------------------------------

echo "== Backing up via $FROM =="
if [ "$FROM" = "restic" ]; then
    dc exec -T backup /opt/backup/restic-backup.sh
else
    # Neither a flat sleep nor an mtime-based "-newer" file check proved reliable: litestream
    # 0.5's LTX replica periodically compacts already-shipped segments into higher levels,
    # which bumps mtimes without that reflecting when the *newest* write actually landed, and
    # how quickly litestream notices a WAL change at all varies by host (bind-mounted volumes
    # under Docker Desktop on Windows do not reliably propagate filesystem-change events into
    # its Linux VM, so it can fall back to slow polling there specifically). So: actually
    # restore the live replica into a throwaway scratch copy and compare its content against
    # the live database, repeating until they agree or a generous timeout elapses.
    live_link_tokens=$(dc --progress quiet exec -T backup sqlite3 /data/evertold.db "SELECT count(*) FROM link_token;" 2>/dev/null | tr -d '[:space:]')
    replica_check="$DRILL_DIR/replica-check"
    replica_ready=0
    for _ in $(seq 1 24); do
        rm -rf "$replica_check"
        mkdir -p "$replica_check"
        if dc --progress quiet run --rm --no-deps --entrypoint litestream \
            -v "$(winpath "$replica_check"):/replica-check" litestream \
            restore -o /replica-check/evertold.db /data/evertold.db >/dev/null 2>&1; then
            replica_link_tokens=$(dc --progress quiet run --rm --no-deps \
                -v "$(winpath "$replica_check"):/replica-check" backup \
                sqlite3 /replica-check/evertold.db "SELECT count(*) FROM link_token;" 2>/dev/null | tr -d '[:space:]')
            if [ -n "$replica_link_tokens" ] && [ "$replica_link_tokens" = "$live_link_tokens" ]; then
                replica_ready=1
                break
            fi
        fi
        sleep 5
    done
    rm -rf "$replica_check"
    if [ "$replica_ready" != "1" ]; then
        echo "REFUSING: the litestream replica never caught up to the live database in time." >&2
        exit 1
    fi
fi

# --- 6. Destroy ----------------------------------------------------------------------------

echo "== DESTROYING (this is the point of the drill) =="
# `down -v` removes the named `drill_data` volume along with the containers -- the next
# `run`/`up` that references it creates a fresh, empty one automatically.
dc down -v --remove-orphans
if [ "$FROM" = "restic" ]; then
    # A dead NAS takes BOTH the live data volume and the second volume holding the Litestream
    # replica with it (docs/ops/BACKUPS.md) -- only the off-site restic repo survives. Simulate
    # that fully, or a restic-path drill would be quietly restoring from the live replica.
    rm -rf "$DRILL_DIR/litestream-replica"
    mkdir -p "$DRILL_DIR/litestream-replica"
fi
echo "DESTROYED"

# --- 7. Restore ------------------------------------------------------------------------------

echo "== Restoring from $FROM =="
if [ "$FROM" = "restic" ]; then
    RESTORE_TARGET="$DRILL_DIR/restic-restore-target"
    rm -rf "$RESTORE_TARGET"
    mkdir -p "$RESTORE_TARGET"
    dc run --rm --no-deps -e RESTIC_PASSWORD_FILE=/run/secrets/restic-password \
        -v "$(winpath "$RESTORE_TARGET"):/restore-target" backup \
        restic restore latest --target /restore-target
    # /data is the named volume, not a host path -- land restic's recovered tree into it via
    # a throwaway container that mounts both. evertold.db* is excluded: it may be a torn
    # live-file copy (see the litestream restore right below, which is the trustworthy one).
    dc run --rm --no-deps -v "$(winpath "$RESTORE_TARGET"):/restic-restore:ro" app \
        sh -c 'cp -a /restic-restore/data/. /data/ && rm -f /data/evertold.db /data/evertold.db-wal /data/evertold.db-shm'
    # The live-file copy restic took of evertold.db may be mid-write; the Litestream replica
    # it also snapshotted is the trustworthy source (see docs/ops/BACKUPS.md). A REPLICA_URL
    # (not a DB_PATH) since this replica isn't at the path ops/litestream.yml's config knows.
    dc run --rm --no-deps --entrypoint litestream \
        -v "$(winpath "$RESTORE_TARGET/backup/litestream"):/restored-replica:ro" litestream \
        restore -o /data/evertold.db file:///restored-replica/evertold
else
    # A DB_PATH, not the replica path -- litestream resolves the replica location itself
    # from ops/litestream.yml (still mounted at /etc/litestream.yml, its default -config).
    dc run --rm --no-deps --entrypoint litestream litestream \
        restore -o /data/evertold.db /data/evertold.db
fi

# --- 8. Boot the restored instance ----------------------------------------------------------

echo "== Booting the restored instance =="
dc up -d app
if boot_body=$(wait_for_health); then
    record "boot" "PASS" "app healthy after restore"
    # The manifest oracle has to travel back into the (now fresh) named volume too, once
    # there's a running container to `compose cp` it into.
    dc cp "${DRILL_DIR_DOCKER}/artifacts/drill-manifest.json" app:/data/drill-manifest.json
else
    record "boot" "FAIL" "app never became healthy -- check 'docker compose -p $PROJECT logs app';\
 an exit code of 2 or 3 from evertold.ops.migrate means the restore itself is what's damaged"
    boot_body=""
fi

# --- 9. Verify (every check runs regardless of earlier failures) ---------------------------

if [ -n "$boot_body" ]; then
    # --no-color/--progress quiet keep Compose's own container-lifecycle chatter (which
    # otherwise lands on stderr) out of what a human reads as the check's own detail; the
    # PRAGMA output itself always comes through stdout, uncontaminated either way.
    if integrity_out=$(dc --progress quiet run --rm --no-deps backup sqlite3 /data/evertold.db "PRAGMA integrity_check;" 2>/dev/null) && [ "$(echo "$integrity_out" | tr -d '[:space:]')" = "ok" ]; then
        record "sqlite integrity_check" "PASS" "ok"
    else
        record "sqlite integrity_check" "FAIL" "$integrity_out"
    fi

    if fk_out=$(dc --progress quiet run --rm --no-deps backup sqlite3 /data/evertold.db "PRAGMA foreign_key_check;" 2>/dev/null) && [ -z "$fk_out" ]; then
        record "sqlite foreign_key_check" "PASS" "no violations"
    else
        record "sqlite foreign_key_check" "FAIL" "${fk_out:-non-empty violation list}"
    fi

    if dc exec -T -u evertold app python -m evertold.ops.manifest verify /data/drill-manifest.json >/tmp/evertold-drill-manifest-verify.log 2>&1; then
        record "manifest verify" "PASS" "row counts, entry digest, and sample all matched"
    else
        record "manifest verify" "FAIL" "$(tail -5 /tmp/evertold-drill-manifest-verify.log | tr '\n' '; ')"
    fi

    if dc exec -T -u evertold app python -m evertold.search.maintenance >/tmp/evertold-drill-fts.log 2>&1; then
        record "FTS rebuild" "PASS" "$(tail -1 /tmp/evertold-drill-fts.log)"
    else
        record "FTS rebuild" "FAIL" "$(tail -5 /tmp/evertold-drill-fts.log | tr '\n' '; ')"
    fi

    if echo "$boot_body" | grep -q '"journal_mode":"wal"'; then
        record "HTTP /api/health" "PASS" "journal_mode: wal"
    else
        record "HTTP /api/health" "FAIL" "$boot_body"
    fi

    term=$(json_field "$DRILL_DIR/artifacts/drill-search-check.json" term)
    entry_id=$(json_field "$DRILL_DIR/artifacts/drill-search-check.json" entry_id)
    claim_url=$(json_field "$DRILL_DIR/artifacts/drill-search-check.json" claim_url)
    token="${claim_url#*#}"
    jar="$DRILL_DIR/artifacts/cookie-jar"
    if curl -fsS -c "$jar" -X POST "http://localhost:${DRILL_PORT}/api/auth/claim" \
        -H 'Content-Type: application/json' -d "{\"token\":\"${token}\"}" >/dev/null; then
        search_body=$(curl -fsS -b "$jar" -G "http://localhost:${DRILL_PORT}/api/search" --data-urlencode "q=${term}" || echo "")
        if echo "$search_body" | grep -q "\"entry_id\":\"${entry_id}\""; then
            record "HTTP search round-trip" "PASS" "found entry ${entry_id} via term '${term}'"
        else
            record "HTTP search round-trip" "FAIL" "term '${term}' did not surface entry ${entry_id}"
        fi
    else
        record "HTTP search round-trip" "FAIL" "claim of the search-check link failed"
    fi

    if dc exec -T -u evertold app python -m evertold.ops.manifest write /data/drill-restored-manifest.json >/dev/null 2>&1; then
        dc cp app:/data/drill-restored-manifest.json "${DRILL_DIR_DOCKER}/artifacts/drill-restored-manifest.json" >/dev/null 2>&1 || true
    fi
fi

# --- 10. Report ------------------------------------------------------------------------------

echo
echo "== Restore drill report (--from $FROM) =="
printf '%-26s %-6s %s\n' "CHECK" "RESULT" "DETAIL"
overall=0
for i in "${!CHECK_NAMES[@]}"; do
    printf '%-26s %-6s %s\n' "${CHECK_NAMES[$i]}" "${CHECK_RESULTS[$i]}" "${CHECK_DETAILS[$i]}"
    [ "${CHECK_RESULTS[$i]}" = "FAIL" ] && overall=1
done

echo
echo "-- Row counts: manifest (pre-destruction) vs. restored instance --"
echo "Pre-destruction:"
cat "$DRILL_DIR/artifacts/drill-manifest.json" 2>/dev/null || echo "  (not available)"
echo "Restored:"
cat "$DRILL_DIR/artifacts/drill-restored-manifest.json" 2>/dev/null || echo "  (not available -- boot or write failed)"
echo

if [ "$overall" -eq 0 ]; then
    echo "DRILL PASS"
else
    echo "DRILL FAIL"
fi
exit "$overall"
