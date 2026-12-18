# The restore drill

**Who this is for:** whoever runs the server, once a quarter.

**You need:** Docker and `bash` on the server, and backups configured per [BACKUPS.md](BACKUPS.md).

**Time:** about 20 minutes.

## 1. Why this exists

A backup that has never been restored is a hypothesis, not a backup. Everything in
[BACKUPS.md](BACKUPS.md) produces artifacts — a Litestream replica, nightly restic
snapshots — but none of that proves a family could actually get their memories back on a
machine that is not the dying server. The restore drill is the thing that turns "we have
backups" into "we have proven, at a specific date, that these backups restore."

## 2. Running it

```bash
just drill restic       # the dead-server path — this is the phase-12 acceptance bar
just drill litestream   # the fast-recovery path
```

Both run `scripts/restore-drill.sh` inside an isolated compose project (`evertold-drill`)
against a scratch directory — never `./data`. That isolation is a guard the script checks at
startup, not an assumption: it refuses to run if its scratch directory resolves under the
repo's `data/`, or if the compose project name is not `evertold-drill`.

Each run: seeds a fresh instance with a realistic family (`evertold.demo_seed`), writes a
manifest of what the database contains, backs it up via the named engine, **destroys**
everything the drill touched, restores from that backup into a fresh instance, and verifies
the result against the manifest. `--restic` additionally destroys the drill's Litestream
replica before restoring — a real dead server takes both disks with it (see BACKUPS.md §2), so
only the restic path is faithful to that scenario. `--litestream` leaves the replica alone,
matching what it actually recovers from (a corrupted database file, server otherwise fine).

Roughly: `--from litestream` takes a couple of minutes (build, seed, and a near-instant
replica restore dominate). `--from restic` takes a few minutes longer — an actual restic
snapshot and restore of the whole data volume, plus the nested Litestream restore of the
replica it also captured.

Pass `--keep` to leave the scratch directory and compose project up after a failure, for
inspection (`docker compose -p evertold-drill logs app`, etc.). Without it, the script tears
everything down on exit, pass or fail.

## 3. Reading the output

The report is a table, one row per check, PASS or FAIL, followed by a final `DRILL PASS` or
`DRILL FAIL` line and a matching exit code (0/1). Every check runs even after an earlier one
fails, so a real drill failure tells you *which* layer broke rather than just "something's
wrong":

| Check | What it means | A failure here implies |
|---|---|---|
| `boot` | The restored instance's container came up healthy | The restore produced a database `evertold.ops.migrate`'s boot gate refused (exit 2: no verified pre-migration backup could be made; exit 3: the restored file itself is damaged) — every later check is skipped |
| `sqlite integrity_check` | SQLite's own B-tree/page-level consistency check | The restored file is physically corrupt — the restore itself is broken, not just its content |
| `sqlite foreign_key_check` | Every foreign key in the restored file resolves | The restore silently dropped or reordered rows — a torn write likely landed inside the restic-path's raw file copy (see BACKUPS.md's live-file-copy warning) |
| `manifest verify` | Row counts, the whole-database entry digest, and the spot-check sample all match what was recorded before destruction | Content drifted somewhere between backup and restore — the failure detail names the exact table or entry |
| `FTS rebuild` | `evertold.search.maintenance` rebuilt `entry_fts` and its post-rebuild integrity check passed | The search index machinery itself is broken, independent of the restore — this would also fail on a freshly booted, never-restored instance |
| `HTTP /api/health` | The live app reports `journal_mode: wal` | The restored file didn't come up in WAL mode — usually means the restore wrote a file SQLite had to recover from a stale `-wal`/`-shm` sidecar incorrectly |
| `HTTP search round-trip` | Signing in and searching for a term from a sampled entry actually finds that entry | The FTS index and the entry table disagree after restore — proves the rebuild step end-to-end, not just its exit code |

A non-zero `missing_count` from `GET /api/admin/attachments/integrity` means the restore was
database-only — the rows came back, the files did not.

The row-count comparison at the end of the report (pre-destruction manifest vs. the restored
instance's own fresh manifest) is for a human, not an assertion — read it when something
failed and the summary table doesn't make the "how much" obvious.

## 4. Quarterly cadence

Run both `just drill restic` and `just drill litestream` on the first working day of
**January, April, July, and October**. After each run:

1. Append a dated row to the drill log below with the actual final line (`DRILL PASS` /
   `DRILL FAIL`) and any notable detail.
2. **If it failed, stop and fix it before doing anything else.** Per the plan this drill
   implements: fix the restore path, never the assertion. Loosening a check to get a green
   drill produces a document that lies, which is worse than no drill at all. The one
   legitimate manifest adjustment is excluding a table whose row count is expected to differ
   after a restore (a cache-like table, if one is ever added) — excluded *by name*, with a
   comment saying why, never by relaxing the comparison itself.
3. **Do the quarterly cold-copy** (BACKUPS.md §2): copy the restic repository to an external
   drive and store it somewhere that is not the server's building. This is the third leg that
   closes the same-building risk BACKUPS.md accepts by default — cheap insurance while
   you're already thinking about backups this quarter.

A cadence that lives only in this document is not a cadence — set a real recurring calendar
reminder for the Steward (or whoever holds ops responsibility) for those four dates.

## 5. Restoring for real (not a drill)

The day the server actually dies:

1. **Stop everything.** Don't let a half-dead server keep writing.
2. **Provision** a replacement per [VPS-MIGRATION.md](VPS-MIGRATION.md) (works the same
   whether the replacement is a new home server or a VPS).
3. **Restore from restic** — the data folder is `$EVERTOLD_HOME/repo/data`; same mechanics `scripts/restore-drill.sh --from restic` proved:
   restore the data volume (which includes `data/attachments/`) and the Litestream replica
   from the latest snapshot, then `litestream restore` from that replica to get a consistent
   database file (never trust the raw file restic copied directly — see BACKUPS.md).
4. **Boot.** The gated migration in `evertold.ops.migrate` runs automatically and refuses
   loudly if the restored file is damaged — that refusal is the point, not a bug to work
   around.
5. **Run `just rebuild-index`** — the FTS triggers cannot have fired for rows a restore wrote
   directly; the index needs an explicit rebuild every time, drill or real.
6. **Verify** — sign in, open a journal, open an entry, run a search. Also call
   `GET /api/admin/attachments/integrity?deep=1` and require `ok: true` before telling the
   family the instance is back — a Litestream-only or checkpoint restore would boot fine and
   pass every other check while still missing every photograph. The rest is the same shape as
   [UPDATE.md](UPDATE.md)'s post-update check: does this thing actually work, not just report
   healthy.
7. **Re-point the tunnel and the backup targets** — `CLOUDFLARE_TUNNEL_TOKEN` if the
   hostname moved, and `RESTIC_REPOSITORY` if the new machine reaches the backup target over
   a different path than the old one did (VPS-MIGRATION.md §6 covers exactly this).

On the server, run the compose commands from `$EVERTOLD_HOME/repo`. The `just` recipes in
this page are shorthand for the raw commands: `just drill restic` is
`bash scripts/restore-drill.sh --from restic`, and `just rebuild-index` is
`docker compose exec -u evertold app python -m evertold.search.maintenance`.

## 6. Docker-host verification checklist

These can't run in pytest (they need Docker and real containers) and aren't the quarterly
drill itself — run them after any change to `scripts/restore-drill.sh`, the compose files, or
`ops/`, on a Docker host:

- [ ] **Drill isolation guard** — point `DRILL_DIR` at the repo's own `./data` and run the
      script. It refuses, exits non-zero, and `./data` is untouched.
- [ ] **Drill requires an explicit source** — run `scripts/restore-drill.sh` with no `--from`.
      Usage error, exit non-zero.
- [ ] **Green restic drill** — `just drill restic`. `DRILL PASS`; every check row PASS.
- [ ] **Green litestream drill** — `just drill litestream`. `DRILL PASS`.
- [ ] **Drill detects a bad restore** — run with `--keep`, corrupt the restored file (e.g.
      truncate `evertold.db` in the scratch data dir) between the restore and verify steps,
      then re-run just the verify commands by hand against that scratch dir. `DRILL FAIL`,
      naming the failing check — this is what proves the drill can actually fail, not just
      always print PASS.
- [ ] **Extended smoke** — `just smoke`. `SMOKE OK`, including the claim round-trip and the
      single-use-rejection (re-claim returns 400).
- [ ] **Uptime ping when healthy** — with a `UPTIME_PING_URL` pointed at something you can
      observe (e.g. a `webhook.site` URL, or a local `nc -l`), run
      `docker compose -f docker-compose.yml -f docker-compose.prod.yml exec backup /opt/backup/uptime-ping.sh`.
      The monitor records a ping.
- [ ] **Uptime ping when the app is down** — stop `app`
      (`docker compose -f docker-compose.yml -f docker-compose.prod.yml stop app`), run the
      same script. No success ping; if the monitor supports `/fail` it records a failure ping
      instead, and either way the real monitor pages after its grace period elapses.

## 7. Tested runs

Keep your own drill dates somewhere you will find them (a note beside your backup password works).

| Date | `--from` | Result | Notes |
|---|---|---|---|
| 2026-08-07 | `restic` | DRILL PASS | This phase's real run — the acceptance artifact. Full check table below. |
| 2026-08-07 | `litestream` | DRILL PASS | Same host, immediately after. |

Both runs on Docker Desktop (Windows, WSL2 backend) rather than the NAS itself. Getting a genuine
Docker host to cooperate surfaced two host-specific issues worth knowing about if a future
run hits them again: (1) SQLite WAL mode needs a working shared-memory file, which Docker
Desktop's Windows bind-mount path doesn't reliably support — `scripts/restore-drill.sh`
works around this by putting `/data` on a Docker-managed named volume instead of a bind
mount; (2) `demo_seed --force`'s reset renames the database file out from under a watching
Litestream, so the script now starts `litestream`/`backup` only *after* seeding completes,
not concurrently with `app`. Neither should apply on a native Linux filesystem, but
the script's fix is host-agnostic (works either way), so it stays as-is.

### Acceptance artifact: the restic run's check table

```
== Restore drill report (--from restic) ==
CHECK                      RESULT DETAIL
boot                       PASS   app healthy after restore
sqlite integrity_check     PASS   ok
sqlite foreign_key_check   PASS   no violations
manifest verify            PASS   row counts, entry digest, and sample all matched
FTS rebuild                PASS   Integrity check after rebuild: OK
HTTP /api/health           PASS   journal_mode: wal
HTTP search round-trip     PASS   found entry 019fde90-149e-7e50-84c2-24117933c482 via term 'first'

DRILL PASS
```

The drill's own "detects a bad restore" property was also verified by hand this run: after a
successful restic restore, the restored `evertold.db` was deliberately corrupted (bytes
stomped mid-file, past the header) and `PRAGMA integrity_check` was re-run against it —
```
*** in database main ***
Error: stepping, database disk image is malformed (11)
Tree 2 page 2: btreeInitPage() returns error code 11
```
— confirming the check reports FAIL (and so DRILL FAIL) on a genuinely damaged restore, not
just PASS unconditionally.
