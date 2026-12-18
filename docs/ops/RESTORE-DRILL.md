# The restore drill

**Who this is for:** whoever runs the server, once a quarter.

**You need:** Docker and `bash` on the server, and backups configured per [BACKUPS.md](BACKUPS.md).

**Time:** about 20 minutes.

## 1. Why this exists

A backup that has never been restored is a hypothesis, not a backup. Everything in
[BACKUPS.md](BACKUPS.md) produces artifacts — a Litestream replica, nightly restic
snapshots — but none of that proves a family could actually get their memories back on a
machine that is not the dying server.

## 2. Running it

```bash
just drill restic       # the dead-server path
just drill litestream   # the fast-recovery path
```

The drill works on a scratch copy in its own containers and never touches your data. Each
takes a few minutes.

> **What the drill does, step by step:** it seeds a fresh instance with a realistic family
> (`evertold.demo_seed`), writes a manifest of what the database contains, backs it up via the
> named engine, **destroys** everything the drill touched, restores from that backup into a
> fresh instance, and verifies the result against the manifest. It runs `scripts/restore-drill.sh`
> inside an isolated compose project (`evertold-drill`) and refuses to run if its scratch
> directory resolves under the repo's `data/`, or if the project name is not `evertold-drill`.
> The restic run also destroys the drill's Litestream replica before restoring, because a real
> dead server takes both disks with it; the litestream run leaves the replica alone, matching
> what it actually recovers from (a corrupted database file, server otherwise fine).

> **Investigating a failure:** pass `--keep` (`bash scripts/restore-drill.sh --from restic --keep`)
> to leave the scratch directory and compose project up after a failure, for inspection
> (`docker compose -p evertold-drill logs app`, etc.). Without it, the script tears
> everything down on exit, pass or fail.

## 3. Reading the result

The last line is `DRILL PASS` or `DRILL FAIL`. On a pass, you are done.

### If it says DRILL FAIL

The report is a table, one row per check, PASS or FAIL, with a matching exit code (0/1).
Every check runs even after an earlier one fails, so a failure tells you *which* layer broke
rather than just "something's wrong":

| Check | What it means | A failure here implies |
|---|---|---|
| `boot` | The restored instance's container came up healthy | The restore produced a database `evertold.ops.migrate`'s boot gate refused (exit 2: no verified pre-migration backup could be made; exit 3: the restored file itself is damaged) — every later check is skipped |
| `sqlite integrity_check` | SQLite's own B-tree/page-level consistency check | The restored file is physically corrupt — the restore itself is broken, not just its content |
| `sqlite foreign_key_check` | Every foreign key in the restored file resolves | The restore silently dropped or reordered rows — a torn write likely landed inside the restic-path's raw file copy |
| `manifest verify` | Row counts, the whole-database entry digest, and the spot-check sample all match what was recorded before destruction | Content drifted somewhere between backup and restore — the failure detail names the exact table or entry |
| `FTS rebuild` | `evertold.search.maintenance` rebuilt `entry_fts` and its post-rebuild integrity check passed | The search index machinery itself is broken, independent of the restore — this would also fail on a freshly booted, never-restored instance |
| `HTTP /api/health` | The live app reports `journal_mode: wal` | The restored file didn't come up in WAL mode — usually means the restore wrote a file SQLite had to recover from a stale `-wal`/`-shm` sidecar incorrectly |
| `HTTP search round-trip` | Signing in and searching for a term from a sampled entry actually finds that entry | The FTS index and the entry table disagree after restore — proves the rebuild step end-to-end, not just its exit code |

A non-zero `missing_count` from `GET /api/admin/attachments/integrity` means the restore was
database-only — the rows came back, the files did not.

The row-count comparison at the end of the report (pre-destruction manifest vs. the restored
instance's own fresh manifest) is for a human, not an assertion — read it when something
failed and the summary table doesn't make the "how much" obvious.

## 4. Every quarter

Run both `just drill restic` and `just drill litestream` on the first working day of
**January, April, July, and October**. After each run:

1. Write down the date and the last line.
2. **If it failed, stop and fix it before anything else.** Never edit the drill to make it
   pass; [open an issue](https://github.com/TheGeneCode/EverTold/issues) if you cannot tell
   why it failed.
3. **Do the quarterly cold-copy** ([BACKUPS.md](BACKUPS.md#4-the-same-building-risk)): copy the
   restic repository to an external drive and store it somewhere that is not the server's
   building. This is the third leg that closes the same-building risk
   [BACKUPS.md](BACKUPS.md#4-the-same-building-risk) accepts by default — cheap insurance
   while you're already thinking about backups this quarter.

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
   database file (never trust the raw file restic copied directly).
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

> **Restoring from Litestream alone:** Litestream replicates `data/evertold.db` and nothing
> else, so a Litestream-only restore (or a checkpoint restore into a fresh volume) comes back
> with every photograph and voice recording listed and none of them present. The rows are in
> the database; the files were never in the replica. Restore `data/attachments/` from the most
> recent restic snapshot, then confirm with `GET /api/admin/attachments/integrity?deep=1`.

> **Files outside the database:** `<data_dir>/unsubscribe_secret` and `<data_dir>/link_secret`
> are plain files beside the database (minted by `mail/secret.py` and `auth/link_secret.py`).
> restic's volume snapshot carries them; Litestream does not. After a database-only restore
> they are minted fresh: unsubscribe links already in family inboxes stop resolving until the
> app re-derives each person's stored hash the next time they are emailed
> (`mail/prefs.py::ensure_unsubscribe_token`), and link mails still queued are suppressed —
> the Steward re-sends them from the person page. Links already delivered keep working.

## 6. What a passing drill looks like

A green restic drill prints:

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

### Tested runs

| Date | Host | Source | Result |
|---|---|---|---|
| 2026-08-07 | Docker Desktop (Windows 11, WSL2) | restic | DRILL PASS |
| 2026-08-07 | Docker Desktop (Windows 11, WSL2) | litestream | DRILL PASS |

> **Docker Desktop on Windows:** the script keeps `/data` on a named volume because SQLite's
> WAL shared memory is unreliable on Windows bind mounts; there is nothing for you to do.
