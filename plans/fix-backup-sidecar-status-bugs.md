# Plan: Fix three backup-sidecar bugs (dead crontab, idle false alarm, ignored Litestream keys)

## Context

On a v1.1.0 NAS install the Steward's backups screen showed a red "continuous copy has fallen
badly behind" banner while Litestream was healthy. Three defects combined: (1) the `git
checkout` during the update rewrote `ops/backup/crontab` as the NAS user, and BusyBox `crond`
silently ignores a crontab not owned by root, so **no scheduled job runs** (Litestream poll,
restic snapshot, uptime ping); (2) `litestream-status.sh` reports `ok:false` whenever no replica
file was written in the last hour, which is the normal state of an idle database; (3) Litestream
0.5.20 logs `field retention not found in type main.ReplicaConfig` for `ops/litestream.yml`, because
0.5 moved retention to a global `snapshot:` block. After this plan, cron survives any update, a
quiet week stays green, a stopped replicator *or* a stopped poller still goes red, and the
Litestream config loads without warnings.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Status poller being rewritten | `ops/backup/litestream-status.sh` |
| Env-overridable status dir convention (`BACKUP_STATUS_DIR`) | `ops/backup/restic-backup.sh:25` |
| Backup image | `ops/Dockerfile.backup` |
| Crontab bind mount to remove | `docker-compose.prod.yml:123`, `scripts/restore-drill.sh:163` |
| How the screen grades the file (unchanged) | `backend/src/evertold/ops/backup_status.py` (`classify`, `ok=false` ⇒ `stale`) |
| Litestream screen copy | `frontend/src/lib/strings.ts:232-238` (`backupLitestreamFresh`, `backupLitestreamStale`, `backupThresholdLitestream`) |
| Bash-script test harness (BASH_ENV function stubs, `os.utime` mtimes) | `backend/tests/test_ops_restic_backup.py`; `from script_support import BASH, posix_path` |
| Existing static tests to move/update | `backend/tests/test_ops_compose.py:738-768` (docker-gated module) |
| Status-file contract docs | `docs/ops/BACKUPS.md` (litestream.json table, ~line 300); manual checks `docs/ops/OPS-CHECKS.md:49-67` |
| Updater already rebuilds local images | `scripts/nas-update.sh:255` (`$COMPOSE up -d --build`) |

## Approach

**Crontab:** stop bind-mounting it. `COPY ops/backup/` already puts it in the image at
`/opt/backup/crontab`; the Dockerfile `install`s it root-owned as `/etc/crontabs/root`. Host file
ownership then can't matter. The only cost is that a crontab edit needs a rebuild, and the
scheduled updater already runs `up -d --build`. Rejected: a `chown` in an entrypoint (adds a
script for no gain), and `COPY --chmod` (needs BuildKit, which we can't assume on DSM).

**Poller:** ask "has every database change reached the replica?" instead of "was the replica
written recently?". Compare the newest replica file mtime with the database's last-write mtime.
Use the `-wal` file when it exists, because transactions land there. Fall back to the db file
when there's no WAL. A passive checkpoint rewrites the db file *after* replication with no new
data, so the db mtime is a noisy signal while a WAL exists. If the replica is caught up (within
`LAG_GRACE`, default 300 s), write `ok:true` with `finished_at` = now, meaning "verified in sync
now". The backend's existing age grading then also catches a dead poller, which is the exact
failure this incident showed. If the replica is behind by more than the grace, pause 5 s and
measure again, to cover the first write after a long idle landing just before Litestream's 1 s
sync. Then write `ok:false` with `finished_at` = the last copy. No backend change is needed.
Rejected: comparing Litestream's local txids. A dead Litestream doesn't advance them either, so
that would miss the main failure, and it would depend on Litestream's internal layout.

**Litestream config:** move retention to the top-level `snapshot:` block (0.5 docs: snapshot
settings are global; a replica-level `retention:` is ignored and leaves the 24h default). Set
`interval: 24h` and `retention: 24h` explicitly. Those equal the defaults, so behaviour is
unchanged and the warnings go away. Drop `retention-check-interval`, which 0.5 doesn't have.

**Screen copy:** with `finished_at` meaning "last verified", "last change 4 minutes ago"
becomes untrue. Reword the three Litestream strings.

Assessment note: ~13 files touched, but most edits are comments and docs. New production
logic is about 90 lines (one shell script) and there's no schema, so it's one plan.

## Implementation Steps
**Model profile:** 0 opus · 5 sonnet · 0 haiku

### Step 1 — Rewrite the Litestream status poller
**Model:** sonnet — full content given; test backstop in Step 2.

Replace `ops/backup/litestream-status.sh` entirely with:

```sh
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
# BusyBox (Alpine): only `stat -c %Y`, `find -type f`, `date -d @N`. No -newermt, no -printf:
# an unsupported flag fails silently inside $(...) under set -eu.
set -eu

STATUS_DIR="${BACKUP_STATUS_DIR:-/data/backup-status}"
DB="${LITESTREAM_DB_PATH:-/data/evertold.db}"
REPLICA="${LITESTREAM_REPLICA_DIR:-/backup/litestream/evertold}"
GRACE="${LITESTREAM_LAG_GRACE_SECONDS:-300}"
RECHECK="${LITESTREAM_RECHECK_SECONDS:-5}"
STATUS_FILE="$STATUS_DIR/litestream.json"
mkdir -p "$STATUS_DIR"

iso() { date -u -d "@$1" +%Y-%m-%dT%H:%M:%SZ; }

newest_replica() {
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
```

Notes for the implementer:
- `"repository": "$REPLICA"` keeps the literal default `/backup/litestream/evertold` in the
  file. `test_litestream_replica_path_is_consistent_across_config_and_scripts` greps for it,
  so don't remove the default.
- `[ -d ] || return 0` inside `newest_replica` must stay. A bare `find` on a missing dir
  under `set -e` in `$(...)` is the silent-failure trap the header warns about.
- Keep LF line endings (the file runs under BusyBox sh).

### Step 2 — Behaviour tests for the poller
**Model:** sonnet — modeled on `backend/tests/test_ops_restic_backup.py`.

Create `backend/tests/test_ops_litestream_status.py`:
- Module docstring: runs the real script under git-bash against a temp `/data` + replica
  tree, using `os.utime` mtimes. `sleep` is stubbed as an exported `BASH_ENV` function, the
  same way `test_ops_restic_backup.py` stubs `restic`/`curl`.
- `pytestmark = pytest.mark.ops`; imports `from script_support import BASH, posix_path`.
- Fixture `ctx(tmp_path)` creates `data/`, `replica/ltx/0/`, `status/`, and a stub file:
  ```sh
  sleep() { echo "sleep $*" >> "$SLEEP_LOG"; if [ -n "${TOUCH_ON_SLEEP:-}" ]; then touch "$TOUCH_ON_SLEEP"; fi; }
  export -f sleep
  ```
  Its `run(env=None)` calls `[BASH, posix_path(SCRIPT)]` with `BACKUP_STATUS_DIR`,
  `LITESTREAM_DB_PATH` (= `data/evertold.db`), `LITESTREAM_REPLICA_DIR`, `SLEEP_LOG` and
  `BASH_ENV` set via `posix_path`, `timeout=30`, `check=False`. It returns
  `(CompletedProcess, parsed status JSON)`.
- Helper `_file(path, age_seconds)`: writes bytes, then `os.utime` to `time.time() - age`.
- Move `test_litestream_status_does_not_use_gnu_only_find_flags` here from
  `test_ops_compose.py`. Keep the comment-stripping and the `-newermt` assertion. Replace
  `assert "-mmin" in code` with `assert "stat -c" in code`, and update its docstring (the
  poller now compares mtimes; `-mmin` is gone).
- Cases are in the Tests table below. Every case also asserts `returncode == 0`, valid JSON,
  `target == "litestream"`, and an integer `replica_bytes`.

### Step 3 — Build the crontab into the image; remove the bind mounts
**Model:** sonnet — small text edits plus one new static-test file.

- `ops/Dockerfile.backup`: change the `RUN chmod` line to
  ```dockerfile
  # Root-owned crontab baked into the image, never bind-mounted: a `git pull` on the host
  # rewrites ops/backup/crontab as the host user, and BusyBox crond silently skips a crontab
  # not owned by root, so every scheduled job stopped with no log line. Editing the crontab
  # now needs a rebuild; the scheduled updater's `up -d --build` does that.
  RUN chmod +x /opt/backup/*.sh \
   && install -o root -g root -m 0600 /opt/backup/crontab /etc/crontabs/root
  ```
- `docker-compose.prod.yml`: delete `- ./ops/backup/crontab:/etc/crontabs/root:ro` from the
  `backup` service volumes.
- `scripts/restore-drill.sh`: delete the same line from the `backup:` override (~line 163).
  Compose merges volume lists by target, so leaving it would put the bind mount back in the drill.
- `ops/backup/crontab`: add a header line: `# Baked into the backup image as /etc/crontabs/root
  (ops/Dockerfile.backup) -- edits need a rebuild.`
- `backend/tests/test_ops_compose.py`: in `test_crontab_entries_reference_existing_backup_scripts`,
  change the docstring's "is mounted verbatim into" to "is baked into the image as". Delete the
  two tests moved out by Steps 2 and 4.
- Create `backend/tests/test_ops_backup_config.py` (`pytestmark = pytest.mark.ops`, **no**
  docker gate; `REPO_ROOT = Path(__file__).resolve().parents[2]`; `yaml = pytest.importorskip("yaml")`
  inside the tests that parse YAML), with the crontab tests from the Tests table.

### Step 4 — Litestream 0.5 snapshot block
**Model:** sonnet — config edit plus a moved test.

`ops/litestream.yml`:
- Header comment: replace "Pinned to litestream 0.5.0" with "Written for litestream 0.5.x (the
  image pin lives in docker-compose.prod.yml)". Keep the `replicas:` list warning. Add: "0.5 made
  snapshot/retention settings global (top-level `snapshot:`). A `retention:` under `replica:` is
  ignored with only a startup WARN, which is how this file ran on the 24h default for a while."
- Add before `dbs:`:
  ```yaml
  # Keep a full day of point-in-time recovery; longer history is restic's job. Both values
  # equal 0.5's defaults, written out so the intent survives a default change.
  snapshot:
    interval: 24h
    retention: 24h
  ```
- Remove `retention:` and `retention-check-interval:` (and their comment) from the replica block.

Move `test_litestream_yml_uses_singular_replica_block_not_list` from `test_ops_compose.py`
into `test_ops_backup_config.py`. Update its docstring to say 0.5.x. Extend it per the Tests
table.

### Step 5 — Screen copy, config comments, docs, changelog
**Model:** sonnet — wording edits.

- `frontend/src/lib/strings.ts`:
  - `backupLitestreamFresh: (age) => \`Copy is up to date — checked ${age}.\``
  - `backupLitestreamStale: (age) => \`Copying may have stopped — last confirmed ${age}.\``
  - `backupThresholdLitestream: 'We check the copy every 15 minutes.'`
- `frontend/src/lib/admin/backupHealth.ts:50` JSDoc example: change to "Copy is up to date —
  checked 4 minutes ago".
- `backend/src/evertold/config.py:247-248` comment and `.env.example:276-277` comment (same
  text in both): "How long since the poller last confirmed the replica caught up before the
  Steward's screen calls it late. The poller runs every 15 minutes, so 60 tolerates three missed
  polls without noise." The key and default don't change.
- `docs/ops/BACKUPS.md` litestream.json table:
  - `ok`: "`false` if a database change has not reached the replica within 5 minutes, there is
    no replica yet, or the database file is missing".
  - `finished_at`: "The poll time when the replica is confirmed caught up ("verified in sync
    now"), otherwise the newest replica file's **mtime**. Either way a stopped poller or a stopped
    replicator ages into stale".
  - `error`: unchanged.
- `docs/ops/OPS-CHECKS.md`:
  - Replace the "stopped replica" check: "point it at a replica whose newest file is 3 hours
    old and a `evertold.db-wal` 1 hour old; `ok` is `false`, `finished_at` is the **old**
    replica mtime".
  - Add an "idle database" check: "replica 3 hours old, db and WAL 4 hours old; `ok` is
    `true`, `finished_at` ≈ now".
  - Extend the "Litestream config accepted" check: "…and the startup log has no
    `unrecognized or duplicate key` WARN".
- `CHANGELOG.md` `## [Unreleased]` → `### Fixed`, add:
  - "Scheduled backup jobs (the off-site snapshot, the continuous-copy check and the uptime
    ping) could silently stop after an update. The backup schedule is now built into the backup
    image. The scheduled updater rebuilds it; a manual update needs `up -d --build`."
  - "The backups screen no longer reports the continuous copy as behind when nobody has written
    anything for a while."
  - "Litestream's 24-hour retention setting is now in the form Litestream 0.5 reads; it was
    being ignored with a startup warning (the default happened to match)."

## Tests

Fixtures: the `ctx` fixture in `backend/tests/test_ops_litestream_status.py` (Step 2). The
static tests in `backend/tests/test_ops_backup_config.py` need no fixture.

| Test | Setup | Expected |
|---|---|---|
| `test_idle_database_caught_up_is_ok` | replica file age 3h; db + wal age 4h | `ok` true, `error` null, `finished_at` within 120 s of now, no `sleep` called |
| `test_same_second_mtimes_are_caught_up` | replica, db, wal all at the same mtime (2h old) | `ok` true |
| `test_wal_within_grace_is_caught_up` | replica 2h old; wal 200 s newer than replica | `ok` true |
| `test_checkpoint_newer_db_ignored_when_wal_exists` | replica 2h; wal 2h + 10 s older than replica; db 1h old | `ok` true (db mtime ignored while a WAL exists) |
| `test_unreplicated_write_is_behind` | replica 3h; wal 1h; `LITESTREAM_RECHECK_SECONDS=0` | `ok` false; `finished_at` == ISO of replica mtime; `error` contains both ISO times |
| `test_behind_rechecks_once_and_recovers` | replica 3h; wal 1h; `TOUCH_ON_SLEEP` = the replica file | `sleep 5` in `SLEEP_LOG` exactly once; `ok` true |
| `test_behind_after_recheck_stays_behind` | as above without `TOUCH_ON_SLEEP` | one `sleep 5`; `ok` false |
| `test_no_wal_falls_back_to_db_file` | no wal; db 1h; replica 3h; recheck 0 | `ok` false |
| `test_missing_replica_dir_reports_null` | replica dir absent | `ok` false, `finished_at` null, `replica_bytes` 0, exit 0 |
| `test_empty_replica_dir_reports_null` | replica dir exists, no files | `ok` false, `finished_at` null |
| `test_missing_database_reports_error` | replica 1h; no db, no wal | `ok` false, `finished_at` == replica ISO, `error` non-null |
| `test_litestream_status_does_not_use_gnu_only_find_flags` | moved (Step 2) | no `-newermt` in code lines; `stat -c` present |
| `test_backup_crontab_is_not_bind_mounted` (config file) | YAML-parse every `docker-compose*.yml` at repo root | no service volume (short string or long-form `target`) ends at `/etc/crontabs/...` |
| `test_restore_drill_does_not_mount_crontab` | read `scripts/restore-drill.sh` | `/etc/crontabs` absent |
| `test_dockerfile_installs_root_owned_crontab` | read `ops/Dockerfile.backup` | contains `install -o root -g root -m 0600 /opt/backup/crontab /etc/crontabs/root` |
| `test_litestream_yml_uses_singular_replica_block_not_list` (moved + extended) | parse `ops/litestream.yml` | existing asserts, plus `retention` and `retention-check-interval` not in `replica`; `doc["snapshot"]["retention"] == "24h"` and `doc["snapshot"]["interval"] == "24h"` |

## Verification

- `just check-fast` (lint at 0 warnings + unit tests, both stacks; covers the strings change).
- `just test-api-ops` (required: touches `ops/`, `scripts/` and `docker-compose.prod.yml`; runs
  both new `ops`-marked files and the docker-gated `test_ops_compose.py`).
- Smoke (human, after release): on the NAS the scheduled updater's `up -d --build` rebuilds
  the backup image. Then:
  - `docker compose $(bash scripts/prod-compose-args.sh) exec backup ls -l /etc/crontabs/root`
    shows `root root`.
  - Within 15 minutes, `data/backup-status/litestream.json` has a new `started_at`, `ok:true`
    and `finished_at` ≈ the poll time, even with no recent writes.
  - The Litestream log has no `unrecognized or duplicate key` WARN.
  - The temporary `chown root:root ops/backup/crontab` done on the NAS can stay; the file is no
    longer mounted.
