# Plan: Ops, backups & NAS deployment — Phase 4: Backup engines (Litestream + restic)

## Notes for future plans (from Phase 3)

- `backend/src/evertold/logging_config.py`'s `RedactingFilter` is wired into every Python
  logger via `configure_logging()` in `main.py::create_app()`. If this phase adds a Python
  module that logs anything about the restic/Litestream setup (a repository password, a B2
  key, a `rest-server` credential), it goes through the same filter for free — but the
  filter only recognizes `token`/`secret`/`password`/`authorization` as key names (see
  `_QUOTED_TOKEN_PATTERN`/`_BARE_TOKEN_PATTERN`/`_BEARER_TOKEN_PATTERN`), so a differently-
  named credential (`repo_key`, `b2_account_id`, etc.) would **not** be redacted — log it
  under one of the recognized names, or extend the pattern's alternation, don't assume the
  filter catches everything credential-shaped.
- Any new authenticated, high-frequency route added elsewhere should bucket rate limits by
  `session_bucket(request, prefix, session_id=current.session.id)`
  (`backend/src/evertold/auth/ratelimit.py`), not by address — the household-behind-one-NAT
  problem `client_bucket` has is why `/api/sync/*` and `/api/search` moved off it in phase 3.
  Not directly relevant to backup sidecars (they aren't HTTP routes), but relevant if this
  phase adds a status-polling endpoint the SPA calls frequently.
- New environment variables belong in `.env.example` **with the comment on the line above the
  key, never inline** (dotenv parsers treat `# ...` after `=` as part of the value) — see the
  phase-3 additions (`EVERTOLD_SYNC_ATTEMPTS_PER_MINUTE`, `EVERTOLD_LOG_LEVEL`, etc.) for the
  established style, and add a matching row to `README.md`'s Configuration table.

## Phase Context

Phase 4 of 7. Phase 1 established the production compose profile the sidecars attach to.
(Phases 2–3 are independent of this one; if they have not run yet, this phase still works.)
This phase adds the two backup layers: Litestream replicating the SQLite WAL continuously to
a second NAS volume, and a nightly encrypted restic snapshot of `data/` pushed off the NAS to
a `rest-server` on the desktop PC — plus the machine-readable status files phase 5 renders
and phase 7 restores from.
Run this after `ops-backups-deploy-phase-01.md` is complete.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

Stack decisions (why restic-to-desktop, the accepted same-building risk, the documented B2
swap) live in `plans/ops-backups-deploy/strategy-ops-backups-deploy.md`.

## Context

There are no backups today. `data/evertold.db` on one NAS volume is the only copy of every
memory the family has written. This phase creates the two layers that make "grandma's
memories survive a dead NAS" achievable — but note that this phase only *produces* backups.
Nothing here proves they restore; that is phase 7, and until phase 7 runs green these are
unverified artifacts.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Production compose to extend | `docker-compose.prod.yml` (phase 1) |
| The data volume and its contract | `docker-compose.yml` — `./data:/data`; `Dockerfile` — `EVERTOLD_DATA_DIR=/data` |
| WAL mode Litestream depends on | `backend/src/evertold/db.py` — `_set_sqlite_pragmas` (`PRAGMA journal_mode=WAL`) |
| Just recipe conventions | `justfile` |
| Env doc style (comment **above** the key, never inline) | `.env.example` |
| Atomic write pattern to mirror in shell (`write temp → mv`) | `backend/src/evertold/instance.py` |
| Status-JSON consumer (built next phase) | `backend/src/evertold/ops/backup_status.py` — phase 5 |

## Approach

Two sidecars, both in `docker-compose.prod.yml` only — dev never runs them. `litestream`
mounts the data volume plus a second host path and runs `litestream replicate` continuously.
`backup` is a small purpose-built image (alpine + restic + sqlite + curl + busybox `crond`)
that runs the nightly restic job and, on a shorter interval, polls Litestream's own snapshot
listing. Both write a status JSON to `data/backup-status/`, which is inside the app's data
volume — deliberately, so the status travels with the thing it describes and phase 5's API
can read it with an ordinary file read and no new service dependency.

Restic pushes to `rest-server` on the desktop PC rather than the desktop pulling from an SMB
share: it keeps every moving part inside the compose stack (one place to look when it
breaks), it lets the repo be **append-only** so a compromised NAS cannot delete history, and
switching to Backblaze B2 later is a one-variable change because restic's repository string
is the only thing that differs.

Considered and rejected: a single restic job also covering the live SQLite file with no
Litestream layer. `restic backup` of a WAL-mode database mid-write can capture a torn state;
Litestream exists precisely to give a consistent, continuously-current copy. The restic job
therefore snapshots `data/` *and* the Litestream replica directory, so a restic-only restore
still has a valid database.

## Implementation Steps

### Step 1 — Litestream configuration
**Model:** opus — the config schema differs between Litestream 0.3.x and 0.5.x, and a wrong one replicates nothing while exiting 0.

Create `ops/litestream.yml`.

**Before writing it, pin and verify the version:**

```bash
docker run --rm litestream/litestream:0.5.0 version
docker run --rm litestream/litestream:0.5.0 replicate -h
```

Litestream 0.5.x takes a **singular** `replica:` block per database; 0.3.x takes a
`replicas:` list. Use whichever the pinned image reports and record the version in a comment.
The 0.5.x form:

```yaml
# Continuous replication of the live SQLite database to a second NAS volume. This is the
# fast-recovery layer: worst-case loss is seconds, not a day. It is NOT the off-site layer —
# a dead NAS takes both volumes with it, which is what the nightly restic job is for.
#
# Pinned to litestream 0.5.x, whose config takes a singular `replica:` block. 0.3.x uses a
# `replicas:` LIST; if you bump the image, re-check `litestream replicate -h` first — a
# schema mismatch is accepted silently and replicates nothing.
dbs:
  - path: /data/evertold.db
    replica:
      type: file
      path: /backup/litestream/evertold
      # Keep a full day of point-in-time recovery. Longer history is restic's job.
      retention: 24h
      retention-check-interval: 1h
```

Litestream requires the database to be in WAL mode (it is, per `db.py`) and must be the only
process checkpointing it — nothing in this codebase calls `PRAGMA wal_checkpoint`, so no
change is needed there. Verify that with a grep before finishing this step.

### Step 2 — The Litestream sidecar
**Model:** sonnet — a compose service block, fully specified.

Add to `docker-compose.prod.yml`:

```yaml
  litestream:
    image: litestream/litestream:0.5.0
    command: replicate -config /etc/litestream.yml
    volumes:
      - ./ops/litestream.yml:/etc/litestream.yml:ro
      # Read-write: litestream holds a read lock on the database and needs to open it
      # writable to do so. It never modifies application data.
      - ./data:/data
      # The second NAS volume. Change the host side to a genuinely different physical
      # volume or share — a bind mount into the same disk buys nothing but a typo.
      - ${LITESTREAM_REPLICA_PATH:?set LITESTREAM_REPLICA_PATH in .env}:/backup/litestream
    depends_on:
      app:
        # Wait for health, not start: the app creates and migrates the database file, and
        # litestream against a not-yet-existing path retries noisily and needlessly.
        condition: service_healthy
    restart: unless-stopped
    logging:
      driver: json-file
      options:
        max-size: "10m"
        max-file: "3"
    deploy:
      resources:
        limits:
          memory: 128m
          cpus: "0.25"
```

### Step 3 — The backup sidecar image
**Model:** sonnet — a short Dockerfile from a named base, verified by the image building.

Create `ops/Dockerfile.backup`:

```dockerfile
# The scheduled-jobs sidecar: nightly restic snapshot, Litestream status polling, and
# (from phase 7) the uptime dead-man's-switch ping. One tiny container rather than three,
# because they share a crontab and none of them runs for more than a minute.
FROM alpine:3.21

# restic: encrypted deduplicated snapshots. sqlite: integrity checks during the restore
# drill. curl: health polls and the uptime ping. tzdata: so the crontab's 03:15 means 03:15
# where the family lives, not UTC.
RUN apk add --no-cache restic sqlite curl tzdata ca-certificates

COPY ops/backup/ /opt/backup/
RUN chmod +x /opt/backup/*.sh

# busybox crond in the foreground, logging to stderr so `docker compose logs backup` works.
CMD ["crond", "-f", "-l", "8", "-L", "/dev/stderr"]
```

Build context is the repo root, so `ops/backup/` copies correctly. Add `ops/` to
`.dockerignore`'s exceptions if it is currently excluded — read `.dockerignore` first.

### Step 4 — The nightly restic job
**Model:** opus — retention (`forget --prune`) is the one command here that can destroy backup history if its flags are wrong.

Create `ops/backup/restic-backup.sh`:

```bash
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

restic backup /data /backup/litestream \
    --tag evertold \
    --exclude '/data/backup-status' \
    --exclude '/data/logs' \
    --exclude '/data/dev-mail' \
    --exclude '/data/pre-migration' \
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
```

`restic check --read-data-subset=5%` is what turns "a snapshot exists" into "a snapshot is
readable" without reading the whole repo nightly. `--exclude '/data/logs'` and the others
keep churn out of the deduplicator; `backup-status` is excluded because backing up the
record of the backup is circular.

### Step 5 — Litestream status poller
**Model:** sonnet — a short script mirroring the JSON contract of step 4.

Create `ops/backup/litestream-status.sh`. Litestream does not write a status file, so this
polls it and produces one in the same shape:

```bash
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
if [ -d /backup/litestream/evertold ] \
   && [ -n "$(find /backup/litestream/evertold -type f -newermt '-1 hour' 2>/dev/null | head -1)" ]; then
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
```

`finished_at` is the newest replica file's mtime, not "now" — the whole point is to detect
Litestream having *stopped*, and a poller that stamps its own clock would report a dead
replica as fresh forever. This is the subtle failure this script exists to avoid.

### Step 6 — Crontab and the backup service
**Model:** sonnet — a crontab plus one compose block, both fully specified.

Create `ops/backup/crontab`:

```cron
# m h dom mon dow  command
# Nightly full snapshot, off-peak. TZ comes from the container's TZ env var.
15 3 * * * /opt/backup/restic-backup.sh >> /proc/1/fd/1 2>&1
# Litestream health poll — frequent, because a stopped replicator is silent by construction.
*/15 * * * * /opt/backup/litestream-status.sh >> /proc/1/fd/1 2>&1
```

(Phase 7 adds the uptime-ping line to this file.)

Add to `docker-compose.prod.yml`:

```yaml
  backup:
    build:
      context: .
      dockerfile: ops/Dockerfile.backup
    environment:
      - TZ=${EVERTOLD_INSTANCE_TIMEZONE:-UTC}
      - RESTIC_REPOSITORY=${RESTIC_REPOSITORY:?set RESTIC_REPOSITORY in .env}
      - RESTIC_REPOSITORY_LABEL=${RESTIC_REPOSITORY_LABEL:-desktop}
    volumes:
      - ./ops/backup/crontab:/etc/crontabs/root:ro
      - ./data:/data
      # Read-only: this container reports on the replica and snapshots it, never writes it.
      - ${LITESTREAM_REPLICA_PATH}:/backup/litestream:ro
      # The repository password as a file, not an env var: an env var is visible to anyone
      # who can run `docker inspect`, and it is the only thing standing between a stolen
      # desktop and the family's memories.
      - ${RESTIC_PASSWORD_FILE:?set RESTIC_PASSWORD_FILE in .env}:/run/secrets/restic-password:ro
    depends_on:
      app:
        condition: service_healthy
    restart: unless-stopped
    logging:
      driver: json-file
      options:
        max-size: "10m"
        max-file: "3"
    deploy:
      resources:
        limits:
          # restic's deduplicator is the memory-hungriest thing in the stack.
          memory: 512m
          cpus: "0.5"
```

### Step 7 — Env keys
**Model:** haiku — mechanical `.env.example` additions in the house style.

Append to the production block of `.env.example`:

```
# --- Backups ------------------------------------------------------------------
# Host path of the SECOND NAS volume that receives Litestream's continuous replica. Point
# this at a genuinely different physical volume or share; the same disk buys nothing.
LITESTREAM_REPLICA_PATH=/volume2/backup/evertold

# restic repository. Default: rest-server on the desktop PC (see docs/ops/BACKUPS.md for
# the one-time desktop setup). Swapping to Backblaze B2 is this one line plus two B2 keys:
#   RESTIC_REPOSITORY=b2:evertold-backups:/
RESTIC_REPOSITORY=rest:http://desktop.lan:8000/evertold

# Free-text label shown on the Steward's backup screen so "where does this go" is answerable
# without opening a config file.
RESTIC_REPOSITORY_LABEL=desktop PC (rest-server)

# Host path to a file containing ONLY the restic repository password. A file, not an env
# var: env vars are visible in `docker inspect`. Back this password up somewhere OUTSIDE
# the NAS and outside the repo — without it, every snapshot is permanently unreadable.
RESTIC_PASSWORD_FILE=/volume1/docker/evertold/secrets/restic-password
```

### Step 8 — The backups document
**Model:** sonnet — long-form prose, including a one-time Windows setup runbook and a cost table.

Create `docs/ops/BACKUPS.md`:

1. **The three layers and what each survives** — a table: live `data/` (survives nothing),
   Litestream replica on volume 2 (survives a bad migration, a corrupted database, an
   accidental wipe; **does not** survive a dead NAS, fire, or theft), restic on the desktop
   (survives a dead NAS; **does not** survive a house fire).
2. **The accepted risk, stated plainly** — desktop and NAS are in the same building. Two
   mitigations shipped: the Steward screen shouts when the desktop has been asleep, and this
   document's quarterly cold-copy step. Plus the B2 swap below, which is one line.
3. **One-time desktop setup** — download `rest-server` (single Go binary), create the data
   directory, run `rest-server.exe --path C:\restic-repos --listen :8000 --no-auth` behind
   the LAN only, register it with Task Scheduler "At startup / Run whether user is logged on
   or not", and open the Windows Firewall for TCP 8000 **on the private profile only**.
   Then generate the repository password and record where the off-NAS copy of it lives.
   Explicit warning: the password is not recoverable and losing it makes every snapshot
   permanently unreadable.
4. **Retention policy** — the exact `forget` flags from step 4 and what each keeps, plus a
   worked example of what exists after a year.
5. **Cost table** —
   | Target | Setup | Recurring | Notes |
   |---|---|---|---|
   | Litestream → NAS volume 2 | $0 | $0 | Uses existing disk |
   | restic → desktop PC | $0 | $0 (power) | Chosen. Same building. |
   | restic → Backblaze B2 | $0 | ~$0.006/GB/mo (≈$0.01–0.10/mo at family scale); egress free up to 3× stored | The swap, if the same-building risk ever bites |
   | Quarterly external drive | ~$60 one-off | $0 | The third leg; manual, in the drill checklist |
6. **The B2 swap** — the exact two-line `.env` change plus `restic init`, and a note that no
   script changes.
7. **Reading the status files** — the JSON contract from steps 4–5, field by field, since
   phase 5's API and phase 7's drill both parse it.
8. **What is NOT backed up and why** — `data/logs` (churn, and phase 3 rotates them),
   `data/dev-mail` (dev only), `data/backup-status` (circular), `data/pre-migration`
   (recreated on every migration, and the snapshot already contains the migrated database).

## Tests

The backup engines are shell and compose; their real test is the phase-7 restore drill.
What is testable here is that the artifacts are produced and are well-formed.

| Test name | Setup | Expected result |
|---|---|---|
| `just compose-check` | `.env` with all new keys set | Prod invocation exits 0; all four services resolve |
| `just compose-check` with `RESTIC_REPOSITORY` unset | Remove the key | Fails with `set RESTIC_REPOSITORY in .env` — not a crash-looping container |
| `docker compose ... build backup` | Docker host | Image builds; `docker run --rm <img> restic version` prints a version |
| Litestream config accepted | `docker run --rm -v ./ops/litestream.yml:/etc/litestream.yml litestream/litestream:0.5.0 replicate -config /etc/litestream.yml -exec true` (or the version's equivalent dry-run) | No schema error — the "silently replicates nothing" guard |
| `restic-backup.sh` writes status on success | Run in the container against a throwaway local repo (`RESTIC_REPOSITORY=/tmp/repo`) with seeded `/data` | Exit 0; `data/backup-status/restic.json` exists, parses as JSON, `ok` is `true`, `snapshot_id` is non-null |
| `restic-backup.sh` writes status on failure | Same, with `RESTIC_REPOSITORY` pointing at an unreachable host | Exit non-zero; status file still written with `ok: false` and a non-null `error` — **the failure path must not leave a stale green file** |
| `restic-backup.sh` produces valid JSON from a quote-bearing error | Force an error message containing `"` | `jq . data/backup-status/restic.json` succeeds |
| `litestream-status.sh` reports a stopped replica | Replica dir whose newest file is 3 hours old | `ok` is `false`, `finished_at` is the **old** mtime, not now |
| `litestream-status.sh` with no replica dir at all | Empty mount | `ok` is `false`, `finished_at` is `null`, script exits 0 (reporting, not failing) |

Record these as a checklist in `docs/ops/BACKUPS.md` under "Verifying the engines"; they run
on the Docker host, not in pytest. Phase 5 adds pytest coverage for *parsing* these files,
and phase 7 adds the end-to-end drill.

## Verification

```bash
# Compose parses with all four services
just compose-check

# The sidecar image builds
docker compose -f docker-compose.yml -f docker-compose.prod.yml build backup

# Bring the stack up and let it settle, then confirm both engines are producing artifacts
just prod-up
sleep 60
ls -la data/backup-status/                       # litestream.json appears within 15 min
ls -la "$LITESTREAM_REPLICA_PATH/evertold"       # litestream is writing

# Force one restic run rather than waiting for 03:15
docker compose -f docker-compose.yml -f docker-compose.prod.yml exec backup \
    /opt/backup/restic-backup.sh
cat data/backup-status/restic.json               # ok: true, non-null snapshot_id

# Confirm a snapshot really landed off the NAS
docker compose -f docker-compose.yml -f docker-compose.prod.yml exec backup \
    restic snapshots --tag evertold

# Nothing in the backend changed, but keep the gate green
cd backend && uv run pytest -x -q -n auto && uv run ruff check src tests
```
