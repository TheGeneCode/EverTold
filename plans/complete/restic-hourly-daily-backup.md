# Plan: Hourly restic attempt, one backup per day

## Context
The off-site restic snapshot runs once, at 03:15 (`ops/backup/crontab:3`). A backup host that
is off overnight (the common case for a desktop PC running `rest-server`) misses every run.
Then `/admin/backups` turns amber after 36h and red after 72h, and no backup ever lands. After
this change the `backup` sidecar tries every hour and stops once that day's snapshot has
succeeded. A host that is on for any hour of the day gets that day's backup. Hours when the
host is off leave no failure status and no restic error dump in the logs.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| The nightly job being changed | `ops/backup/restic-backup.sh` (status contract: `write_status`, `fail`) |
| Schedule (bind-mounted verbatim into `/etc/crontabs/root`) | `ops/backup/crontab` |
| Sidecar image: alpine + busybox crond, `curl` already installed | `ops/Dockerfile.backup` |
| Staleness judgement, unchanged, keyed off `finished_at` of the last written status | `backend/src/evertold/ops/backup_status.py` (`classify`, `read_target`) |
| Threshold setting, unchanged (36h) | `backend/src/evertold/config.py:248-251` `backup_restic_stale_hours` |
| BusyBox-safe `find -mmin` precedent | `ops/backup/litestream-status.sh` + `test_litestream_status_does_not_use_gnu_only_find_flags` |
| Script functional-test pattern: `BASH_ENV` function stubs, git-bash resolution, env-var path seams | `backend/tests/test_nas_scripts_functional.py` (`_BASH_ENV_FUNCTIONS`, `bash_env_stubs`, `_posix`, module docstring isolation notes) |
| Resolved git-bash path | `backend/tests/script_support.py` → `BASH` |
| Static script/crontab tests (docker-gated module) | `backend/tests/test_ops_compose.py:709-815` |
| Manual invocations that must keep "always run" semantics | `scripts/restore-drill.sh:303`, `docs/ops/BACKUPS.md` §3, `docs/ops/OPS-CHECKS.md:52-60` |

## Approach
`restic-backup.sh` gets an opt-in `--if-due` flag, and only the crontab passes it. Manual runs
(the restore drill, the BACKUPS.md §3 forced first run, the OPS-CHECKS items) behave exactly
as they do today. In `--if-due` mode the script runs three checks before restic, and each one
exits 0 **without touching `restic.json`**:
1. Another run holds the lock.
2. `restic.json` says `"ok": true` and is younger than 20h, so today's backup is done. This is
   a local file check that makes no network call.
3. For `rest:` repositories only, a credential-free `curl` probe fails with
   *resolve/refused/timeout* (exit 6/7/28), so the host is off. This prints one line.

The Steward screen needs no change. A skipped hour leaves the last good `finished_at` in place,
so the existing 36h/72h thresholds now measure "time since the last successful backup".
Rejected alternatives:
- **Asking restic whether a snapshot exists** (`restic snapshots --latest`): it needs the host
  to be up, which is exactly what is unknown.
- **Treating every restic failure as "host off"**: it would hide a wrong password or a damaged
  repository until the 36h threshold. Real failures still write `ok:false`, and the next hourly
  run retries them.
- **A configurable cron time in `.env`**: still misses any day the host is off at that hour.

## Implementation Steps
**Model profile:** 1 opus · 3 sonnet · 0 haiku

### Step 1 — `--if-due` mode, lock, and reachability probe in `ops/backup/restic-backup.sh`
**Model:** opus — silent-failure invariant: a skipped hour must never write status, a real failure must; POSIX/BusyBox ash only

Edit `ops/backup/restic-backup.sh` (POSIX `sh` under BusyBox ash in `alpine:3.25`, so no
bashisms: no `[[`, no arrays, no `local`, no GNU-only flags). Keep `write_status`, `fail`,
the `restic backup/forget/check` body, the excludes, and the final `SNAPSHOT=` / `write_status
true` lines byte-for-byte. The changes:

1. **Header comment**: add a paragraph saying that cron calls it hourly with `--if-due`, which
   runs at most one successful backup per ~day and exits 0 *without writing status* when the
   day is already done, another run holds the lock, or a `rest:` host is unreachable. Explain
   that a skipped hour leaves the last good `finished_at`, so `/admin/backups` staleness
   (`backend/src/evertold/ops/backup_status.py`, threshold `EVERTOLD_BACKUP_RESTIC_STALE_HOURS`)
   measures time since the last success. Manual runs (no flag) always run, and the restore
   drill and docs/ops/BACKUPS.md §3 rely on that.
2. **Test seams**, replacing the hardcoded `STATUS_DIR=/data/backup-status`:
   ```sh
   # Test seams (backend/tests/test_ops_restic_backup.py points these at tmp_path).
   # Production never sets them.
   STATUS_DIR="${BACKUP_STATUS_DIR:-/data/backup-status}"
   LOCK_FILE="${RESTIC_BACKUP_LOCK:-/tmp/restic-backup.lock}"
   STATUS_FILE="$STATUS_DIR/restic.json"
   # A successful snapshot younger than this means today's backup is done. 20h rather than
   # 24h so the daily slot can drift earlier (host on at 08:00 after yesterday's 09:00 run),
   # not only ever later.
   DUE_AFTER_MINUTES=1200
   ```
3. **Argument parsing**, before `mkdir -p "$STATUS_DIR"`:
   ```sh
   IF_DUE=0
   case "${1:-}" in
       --if-due) IF_DUE=1 ;;
       "") ;;
       *) echo "usage: restic-backup.sh [--if-due]" >&2; exit 2 ;;
   esac
   ```
4. **Lock**, after `mkdir -p`. A first snapshot with media can outlast an hour, and two
   overlapping runs would collide on `forget --prune`'s exclusive repository lock and write a
   spurious `ok:false`:
   ```sh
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
   ```
5. **Due and reachability checks**, `--if-due` only, after the lock:
   ```sh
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
   ```
6. **Move** `STARTED=` and `START_EPOCH=` from the top of the file to just after the block in
   (5), so `started_at` and `duration_seconds` describe the real run. `write_status` reads both
   only when it is called, which is always after this point.

The `export RESTIC_PASSWORD_FILE=/run/secrets/restic-password` line stays where it is, after
the checks.

**Confirm busybox provides `flock`** in the pinned image (Step 2 builds it). If
`command -v flock` is empty there, add `util-linux-misc` to the `apk add` line in
`ops/Dockerfile.backup`. Without `flock`, the `command -v` guard quietly turns the lock off.

### Step 2 — Hourly crontab line and Dockerfile comment
**Model:** sonnet — one-line schedule change plus comment

- `ops/backup/crontab` line 3 becomes
  `15 * * * * /opt/backup/restic-backup.sh --if-due >> /proc/1/fd/1 2>&1`. Replace the
  line-2 comment: "Hourly attempt, at most one successful snapshot a day. `--if-due` skips
  silently once today's is done or the backup host is off (see the script header). TZ comes
  from the container's TZ env var." Keep the field count so
  `test_crontab_entries_reference_existing_backup_scripts` (fields[5] = script path) still
  passes.
- `ops/Dockerfile.backup` lines 1 and 7-8: change "nightly restic snapshot" to "hourly-attempted
  daily restic snapshot". Change the tzdata reason to "so log timestamps and the hourly
  schedule are in the family's local time, not UTC". Apply the `util-linux-misc` addition only
  if Step 1's check required it.
- Build and check the image as described under Verification (busybox smoke).

### Step 3 — Shared `posix_path` helper and the functional test file
**Model:** sonnet — new test file modeled on `test_nas_scripts_functional.py`

1. Move `_posix` from `backend/tests/test_nas_scripts_functional.py:128-139` into
   `backend/tests/script_support.py` as `def posix_path(path: Path) -> str:` (same body and
   docstring, made public). In `test_nas_scripts_functional.py`, delete the local definition,
   change the import to `from script_support import BASH, posix_path`, and rename every
   `_posix(` call to `posix_path(`. Pure move with no behaviour change.
2. Create `backend/tests/test_ops_restic_backup.py`:
   - Module docstring: covers `--if-due` branches by running the real script under git-bash
     with `restic`/`curl` stubbed as `BASH_ENV` shell functions. Point to
     `test_nas_scripts_functional.py`'s docstring for why it uses functions and not `$PATH`
     stubs. `find`/`grep`/`sed` are real.
   - `pytestmark = pytest.mark.ops`. No docker gate: it needs only git-bash.
   - `_BASH_ENV` stub text, written with `newline="\n"`:
     ```sh
     restic() {
         echo "restic $*" >> "$RESTIC_LOG"
         case "$1" in
             backup) return "${FAKE_RESTIC_BACKUP_EXIT:-0}" ;;
             snapshots)
                 case "$*" in *--json*) echo '[{"short_id":"abc12345"}]' ;; esac
                 return 0 ;;
         esac
         return 0
     }
     curl() { echo "curl $*" >> "$CURL_LOG"; return "${FAKE_CURL_EXIT:-0}"; }
     export -f restic curl
     ```
   - Fixture `run_backup(tmp_path)` returns a callable
     `(args: list[str], *, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]`.
     It sets `BASH_ENV`, `RESTIC_LOG`, `CURL_LOG`, `BACKUP_STATUS_DIR` (`posix_path` of
     `tmp_path/"status"`), `RESTIC_BACKUP_LOCK` (`posix_path` of `tmp_path/"lock"`), and a
     default `RESTIC_REPOSITORY=rest:http://evertold:secretpw@backup-host.lan:8000/evertold/`.
     It runs `[BASH, posix_path(script), *args]` with `timeout=30`.
   - Helper `_write_status(dir: Path, *, ok: bool, age_hours: float) -> Path` writes a
     `restic.json` shaped like `write_status` output (`"ok": true,` / `"ok": false,` on its own
     line) and `os.utime`s it to `time.time() - age_hours * 3600`.
   - Cases: see the Tests table.

### Step 4 — Docs, comments, and Steward copy say "daily", not "03:15"/"nightly"
**Model:** sonnet — scattered small text edits needing judgment about tone

- `docs/ops/BACKUPS.md`:
  - Line 25: "nightly snapshot" → "daily snapshot".
  - Line 155: "after its first nightly run" → "after its first run".
  - Line 157: "instead of waiting for the 03:15 schedule" → "instead of waiting for the next
    hourly attempt".
  - Lines 195/201/210/277: "nightly" → "daily".
  - Add a short subsection "### When the backup runs" under §2, before "The repository
    password", saying:
    - The sidecar tries at :15 past every hour (container `TZ`).
    - Once a snapshot succeeds, it skips until ~20h have passed.
    - If a `rest:` host is off, it logs one line and tries again the next hour, without
      marking the backup failed.
    - The backup machine therefore only needs to be on for some hour of the day, not at a
      fixed time.
    - The screen warns after 36h without a success (`EVERTOLD_BACKUP_RESTIC_STALE_HOURS`).
    - Running the script by hand always backs up.
  - Windows-PC section: no change needed. The PC no longer has to be awake at night.
- `backend/src/evertold/config.py:248-250` and `.env.example:256-257`: replace "The nightly
  restic snapshot runs at 03:15. 36 hours tolerates exactly one missed night (a desktop left
  asleep)" with "restic is attempted hourly and succeeds at most once a day. 36 hours tolerates
  exactly one missed day (the backup machine off all day)". No inline comments in
  `.env.example`.
- `docs/CONFIGURATION.md:133`: "36 tolerates one missed night." → "36 tolerates one missed day."
  `docs/CONFIGURATION.md:163`: "nightly off-site snapshot" → "daily off-site snapshot".
- `docs/ARCHITECTURE.md:71` and `:633`, `docs/ops/DEPLOY.md:27`: "nightly" → "daily".
- `frontend/src/lib/strings.ts:229`: `backupThresholdRestic: 'We expect one every day.'`
- `backend/tests/test_ops_compose.py:611-614` docstring: "controls what the crontab's `03:15`
  means" → "controls which local hour the crontab's hourly `:15` slots land on". "shifts the
  nightly backup window" → "shifts the logged times". Also `:712`: "the 3am backup silently
  never happened" → "the daily backup silently never happened".
- `CHANGELOG.md` under `## [Unreleased]`, add `### Changed` with: "The off-site restic backup
  is attempted every hour and runs once a day, so a backup machine that is only switched on
  during the day still gets a daily backup. Hours when it is off no longer count as failures."

## Tests
File: `backend/tests/test_ops_restic_backup.py` (new; fixture `run_backup` and the stubs live in
this file; `posix_path`/`BASH` from `backend/tests/script_support.py`).

| Test name | Setup | Expected |
|---|---|---|
| `test_if_due_with_no_status_runs_and_writes_ok` | no `restic.json`, `FAKE_CURL_EXIT=0` | exit 0; `RESTIC_LOG` has a `backup` line; `restic.json` parses, `ok: true`, `snapshot_id == "abc12345"` |
| `test_if_due_skips_silently_when_todays_backup_succeeded` | `_write_status(ok=True, age_hours=1)` | exit 0; empty stdout; `RESTIC_LOG` and `CURL_LOG` not created; `restic.json` bytes and mtime unchanged |
| `test_if_due_runs_once_success_is_older_than_20h` | `_write_status(ok=True, age_hours=21)` | `backup` called; `restic.json` rewritten (new mtime) |
| `test_if_due_retries_after_a_recent_real_failure` | `_write_status(ok=False, age_hours=1)` | `backup` called (real failures retry hourly) |
| `test_unreachable_host_keeps_last_good_status_and_logs_one_line` | parametrize `FAKE_CURL_EXIT` in 6, 7, 28; `_write_status(ok=True, age_hours=25)` | exit 0; `RESTIC_LOG` absent; `restic.json` bytes/mtime unchanged; stdout is exactly one line containing `not reachable` |
| `test_unreachable_with_no_prior_status_writes_nothing` | no status, `FAKE_CURL_EXIT=7` | exit 0; no `restic.json` (screen keeps showing `missing`) |
| `test_other_curl_failures_fall_through_to_restic` | `FAKE_CURL_EXIT=60` | `backup` called |
| `test_probe_url_carries_no_credentials` | default repo URL, `FAKE_CURL_EXIT=7` | `CURL_LOG` contains `http://backup-host.lan:8000/evertold/` and not `secretpw` |
| `test_non_rest_repository_is_not_probed` | `RESTIC_REPOSITORY=b2:bucket:/` | `CURL_LOG` absent; `backup` called |
| `test_manual_run_ignores_due_window_and_probe` | no args; `_write_status(ok=True, age_hours=1)`; `FAKE_CURL_EXIT=7` | `backup` called; `CURL_LOG` absent |
| `test_manual_run_failure_still_writes_ok_false` | no args; `FAKE_RESTIC_BACKUP_EXIT=1` | exit 1; `restic.json` `ok: false`, `error` non-null |
| `test_unknown_argument_is_rejected_without_writing_status` | args `["--bogus"]` | exit 2; no `restic.json` |
| `test_if_due_gives_way_to_a_running_backup` | skip unless `flock` resolves in `BASH`; `subprocess.Popen([BASH, "-c", 'exec 9>"$0"; flock 9; sleep 5', lock_path])`, wait until the lock file exists | `--if-due` exits 0 in < 5s; `RESTIC_LOG` absent; terminate the holder in `finally` |
| `test_crontab_runs_restic_hourly_with_if_due` | parse `ops/backup/crontab` | the `restic-backup.sh` line has hour field `*`, a numeric minute field, and `--if-due` as the next token |

The stdout assertions read `result.stdout`. A test asserting "no `restic.json` written" must
not pre-create the status dir, because the script's own `mkdir -p` creates it.

## Verification
- `just check-fast`: lint + unit tests, both stacks. Covers the `strings.ts` edit and the
  `script_support` refactor's import.
- `just test-api-ops`: required, because the change touches `ops/`. Runs the new
  `test_ops_restic_backup.py`, the refactored `test_nas_scripts_functional.py`, and
  `test_ops_compose.py`.
- **BusyBox smoke (real image, no repository needed).** Build the sidecar image:
  `docker build -f ops/Dockerfile.backup -t evertold-backup-check .`. Then, in containers from
  that image:
  1. `command -v flock` prints a path. If not, apply Step 1's `util-linux-misc` fallback and
     rebuild.
  2. Write a `restic.json` containing the line `"ok": true,` into a scratch dir and run
     `BACKUP_STATUS_DIR=<that dir> /opt/backup/restic-backup.sh --if-due`. Expect exit 0, no
     output, file unchanged. This proves BusyBox `find -mmin` and `grep` behave like git-bash.
  3. With an empty status dir and
     `RESTIC_REPOSITORY=rest:http://evertold:pw@127.0.0.1:1/evertold/`, run `--if-due`.
     Expect exit 0, one "not reachable (curl exit 7)" line, and no `restic.json`.

  Remove the `evertold-backup-check` image afterwards.
- **Deploy note (no action inside the plan run):** the `backup` image is built locally
  (`build:` in `docker-compose.prod.yml`) and the crontab is bind-mounted. A NAS following
  `main` picks this up on the next `nas-update.sh` cycle, which runs `up -d --build`. On the
  first hourly tick after that, it backs up if the host is reachable and no success is
  recorded in the last 20h.
