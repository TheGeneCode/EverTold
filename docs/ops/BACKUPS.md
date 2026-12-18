# Backing up Evertold

**Who this is for:** whoever runs the server.

**You need:** [DEPLOY.md](DEPLOY.md) done, a second physical disk, and a second machine or a B2/S3 account.

**Time:** about an hour, once.

Every memory your family writes lives in one SQLite file, `$EVERTOLD_HOME/repo/data/evertold.db`,
plus the `attachments` folder beside it. Until this page has been followed once, that is the
only copy. The one-time setup in section 3 must be done and `RESTIC_REPOSITORY` must point at
a real repository before there is any backup.

This document *produces* backups. It does not prove they restore — that's
[the restore drill](RESTORE-DRILL.md). Until that drill has run green at least once, treat
these as unverified artifacts.

**Not to be confused with [test-state checkpoints](CHECKPOINTS.md)**: those are local, manual,
disposable snapshots for testing, deliberately excluded from this backup. Conflating the two
is the one misunderstanding that could get a family's data overwritten.

## 1. The three layers and what each survives

| Layer | Survives | Does NOT survive |
|---|---|---|
| Live `data/` on the server's first disk | Nothing — it's the only copy | Anything |
| Litestream replica on a second physical disk | A bad migration, a corrupted database file, an accidental delete of the live copy | A dead server, fire, or theft (both disks are in the same box) |
| restic on another machine you own | A dead server | A house fire or theft (both machines are in the same building) |

Litestream is the *fast-recovery* layer: worst case, seconds of loss, and a restore is a
file copy. restic is the *off-site* layer: it survives losing the server entirely, at the cost
of restoring from whatever the last nightly snapshot caught (worst case, just under 24h of
loss).

**`<data_dir>/unsubscribe_secret` is not in the SQLite file** — it is a plain file
alongside it, minted lazily by `mail/secret.py`. restic's whole-volume snapshot carries it;
Litestream does not, because it only ever replicates the database. A database-only restore
(Litestream alone, or a checkpoint restore into a fresh volume) therefore mints a new
secret, and every unsubscribe link already sitting in a family's inboxes stops resolving.
The app self-heals — `mail/prefs.py::ensure_unsubscribe_token` re-derives and rewrites each
person's stored hash the next time they're emailed — so this is a note about what a
DB-only restore costs, not a new backup job to set up.

**`<data_dir>/link_secret` sits beside it** (`auth/link_secret.py`) and follows the same rules:
restic's volume snapshot carries it, Litestream does not. Losing it costs only link mails
still queued — their re-derived token no longer matches the stored hash, so they are
suppressed (the Steward re-sends from the person page). Links already delivered keep working.

**What each layer actually copies.** Litestream replicates `data/evertold.db` — the SQLite
database, and nothing else. It has no opinion about `data/attachments/`, and it never will:
it is a database replicator. restic snapshots the whole `/data` volume, so it carries the
database *and* every attachment file. The consequence is worth stating plainly, because it
is invisible until the day it matters: **a Litestream-only restore comes back with every
photograph and voice recording listed and none of them present.** The rows are in the
database; the files were never in the replica. The journal opens, the words are all there,
and the media are broken. If you restore from Litestream alone — or from a checkpoint into a
fresh volume — you must also restore `data/attachments/` from the most recent restic
snapshot, and then confirm it with `GET /api/admin/attachments/integrity`.

## Attachments

Blobs live at `data/attachments/`, named by the sha256 of their contents and sharded two
levels deep. They are immutable and never deleted, so a snapshot's attachment tree only ever
grows and restic's deduplicator never re-uploads a file it has seen before.
`data/attachments/incoming/` holds momentary partial uploads; being caught mid-write in a
snapshot is harmless, since only a completed file is ever named by its digest.

**Watch item:** the `backup` container is capped at 512 MB and restic's deduplicator is the
memory-hungriest thing in the stack — media will push it, and raising the cap is a deliberate
ops decision to make when the nightly job first reports pressure, not something to do
pre-emptively.

## 2. The accepted risk, stated plainly

If the backup machine sits in the same building as the server, a house fire, flood, or
burglary takes out both the live data and the "off-site" restic repository at once. This is
a deliberate, accepted risk for a family-scale, zero-cost setup — not an oversight. (A
bucket in the cloud, route B in section 3, removes it.)

Three mitigations ship with it:

1. **The Steward's backups screen** (`/admin/backups`) shows a loud warning when the backup machine hasn't
   contacted the repository recently — a sleeping or unplugged machine is caught within a
   day, not discovered during an actual disaster.
2. **A quarterly cold-copy step** (below, and in the restore-drill checklist): every few
   months, copy the restic repository to an external drive and store it somewhere else —
   a relative's house, a safe-deposit box, anywhere not the server's building.
3. **The B2 swap** (section 6) removes the same-building risk entirely, for about the cost
   of a coffee a year, whenever it's worth doing.

## 3. One-time setup of the off-site target

Do this once. Pick a route:

- **Route A — a `rest-server` on another machine you own** (a PC, a mini-PC, a second
  server). Free, but it is in your building unless you put it at a relative's house.
- **Route B — a Backblaze B2 or S3 bucket.** About the cost of a coffee a year; off-site by
  default. Skip to [section 6](#6-the-b2-swap), then come back to
  [the repository password](#the-repository-password-and-restic_repository-both-routes).

### Route A: rest-server on another machine

On the machine that will host the restic repository (`<backup-host>` below):

1. **Download `rest-server`.** It's a single Go binary — grab the latest release for that
   machine's OS from the [restic/rest-server releases page](https://github.com/restic/rest-server/releases)
   and put it somewhere durable.
2. **Create a data directory** for the repositories, on a disk with room to grow.
3. **Create the password file.** rest-server authenticates with an htpasswd file. Generate a
   bcrypt entry for the user `evertold` without installing Apache, using Docker (pick a long
   random password; do not reuse the restic repository password):
   ```
   docker run --rm httpd:2.4-alpine htpasswd -nbB evertold <password>
   ```
   Save the single output line as the `.htpasswd` file beside the binary.
4. **Run it by hand** to confirm it starts, with `--private-repos` so the `evertold` user is
   confined to `/evertold/`:
   ```
   rest-server --path <data directory> --listen :8000 --htpasswd-file <path to .htpasswd> --private-repos
   ```
   Append-only mode is **not** used: the nightly `restic forget --prune`
   (`ops/backup/restic-backup.sh`) needs delete rights, and restic itself does not enforce
   append-only; only the server can. The credential is what keeps other LAN devices from
   deleting the only off-site copy. Residual risk: credentials cross the LAN in plain HTTP.
   Snapshot contents stay encrypted client-side, so a sniffer could delete but not read.
5. **Keep it running as a service** (systemd, launchd, Task Scheduler — whatever that
   machine uses) so it survives reboots without anyone logged in, and allow TCP 8000 from
   the server's address only (private network, never the public internet).
6. Continue at [the repository password](#the-repository-password-and-restic_repository-both-routes).

### Example: a Windows PC

The same route A, as the maintainer set it up on a Windows desktop.

1. **Download `rest-server`.** It's a single Go binary — grab the latest Windows release
   from the [restic/rest-server releases page](https://github.com/restic/rest-server/releases)
   and place it somewhere durable, e.g. `C:\rest-server\rest-server.exe`.
2. **Create the data directory**: `C:\restic-repos`.
3. **Create the password file.** Generate the bcrypt entry with the Docker Desktop already
   on that PC (pick a long random password; do not reuse the restic repository password):
   ```
   docker run --rm httpd:2.4-alpine htpasswd -nbB evertold <a long random password>
   ```
   Save the single output line as `C:\rest-server\.htpasswd`. Store the password with the
   restic password backup; it also goes into `RESTIC_REPOSITORY`.
4. **Run it once by hand** to confirm it starts:
   ```
   C:\rest-server\rest-server.exe --path C:\restic-repos --listen :8000 --htpasswd-file C:\rest-server\.htpasswd --private-repos
   ```
   `--private-repos` confines the `evertold` user to `/evertold/`. The repository directory
   (`C:\restic-repos\evertold`) already has that name, so nothing moves. Append-only mode is
   **not** used: the nightly `restic forget --prune` (`ops/backup/restic-backup.sh`) needs
   delete rights, and restic itself does not enforce append-only; only the server can. The
   credential is what keeps other LAN devices from deleting the only off-site copy. Residual
   risk: credentials cross the LAN in plain HTTP. Snapshot contents stay encrypted
   client-side, so a sniffer could delete but not read. Stop it with Ctrl+C once you've
   confirmed it listens.
5. **Register it with Task Scheduler** so it survives reboots and doesn't need anyone
   logged in:
   - Task Scheduler → **Create Task** (not "Create Basic Task" — you need the extra
     options).
   - General tab: name it `restic rest-server`; select **Run whether user is logged on or
     not**; check **Run with highest privileges**.
   - Triggers tab: **New** → **At startup**.
   - Actions tab: **New** → Program: `C:\rest-server\rest-server.exe`; Arguments:
     `--path C:\restic-repos --listen :8000 --htpasswd-file C:\rest-server\.htpasswd --private-repos`.
   - Save, then right-click the task → **Run** to start it without rebooting.
6. **Open the Windows Firewall for TCP 8000 on the Private profile only.** Windows Defender
   Firewall → Advanced Settings → Inbound Rules → New Rule → Port → TCP 8000 → Allow the
   connection → check **Private** only (leave **Domain** and **Public** unchecked) → name
   it `restic rest-server`.
### The repository password and RESTIC_REPOSITORY (both routes)

1. **Generate the repository password.** Anything long and random — a password manager's
   generator is fine. Save it to a file on the server at the path
   `RESTIC_PASSWORD_FILE` points at (see `.env.example`), and **also** write it down or
   store it somewhere off the server: a password manager, a printed copy in a drawer,
   anywhere that isn't only "on the server" or only "on the backup machine."

   **This password is not recoverable.** restic repositories are encrypted client-side;
   there is no reset, no support ticket, no admin override. Lose the password and every
   snapshot — the entire backup history — becomes permanently unreadable. Treat it with
   the same care as the family's actual memories, because losing it is equivalent to never
   having backed them up.
2. Route A: set `RESTIC_REPOSITORY=rest:http://evertold:<htpasswd password>@<backup-host>:8000/evertold/`
   in the server's `.env` (`<backup-host>` is the backup machine's LAN hostname or static
   IP; use letters and digits in the password, or percent-encode URL-special characters).
   The user and password must match `.htpasswd`. Route B: the `b2:` value from section 6.

### Migrating an existing rest-server

Already running rest-server with `--no-auth`? In order: stop the rest-server service;
create `.htpasswd` (route A, step 3); change the service's arguments and start it; update
`RESTIC_REPOSITORY` in the server's `.env`; restart the stack (`docker compose up -d`; the
push-to-NAS helper is `just nas-env`); check the next nightly status on the backup screen
is green.

The `backup` sidecar's first run will call `restic init` automatically the first time it
finds no existing repository at that path — no manual `restic init` step is needed.

## 4. Retention policy

The nightly job (`ops/backup/restic-backup.sh`) runs `restic forget` with:

```
--keep-daily 7 --keep-weekly 5 --keep-monthly 12 --keep-yearly 3
```

- **Daily**: the most recent 7 nightly snapshots are kept in full.
- **Weekly**: one snapshot per week for the last 5 weeks (once a day-snapshot ages out of
  the daily window, the week's remaining representative survives here).
- **Monthly**: one per month for the last 12 months.
- **Yearly**: one per year for the last 3 years.

Worked example, one year in: roughly 7 dailies (this week) + 5 weeklies (this month and
change) + 11 monthlies (older than 5 weeks, within the year) + 1 yearly (the year mark) —
about 24 snapshots kept, not 365. `--prune` reclaims the disk space of everything `forget`
marked unreachable, so the repository's size tracks the kept set, not the nightly count.

## 5. Cost table

| Target | Setup | Recurring | Notes |
|---|---|---|---|
| Litestream → second disk | $0 | $0 | Uses existing disk |
| restic → another machine you own | $0 | $0 (power) | Same building as the server unless you place it elsewhere. |
| restic → Backblaze B2 | $0 | ~$0.006/GB/mo (≈$0.01–0.10/mo at family scale); egress free up to 3× stored | The swap, if the same-building risk ever bites |
| Quarterly external drive | ~$60 one-off | $0 | The third leg; manual, in the restore-drill checklist |

## 6. The B2 swap

If the same-building risk ever needs closing, switching the off-site target to Backblaze B2
is a two-line `.env` change — no script changes, because the repository location is the
only thing that differs to restic:

```
RESTIC_REPOSITORY=b2:<your-bucket-name>:/
RESTIC_REPOSITORY_LABEL=Backblaze B2
```

Plus the two B2 application key environment variables restic expects
(`B2_ACCOUNT_ID` / `B2_ACCOUNT_KEY`), added the same way as any other secret in `.env`.
The first run against the new repository calls `restic init` automatically, same as the
rest-server setup — but note this starts a **new, empty** repository; it does not migrate
existing snapshots from the old one. Keep the old repository around (or cold-copy
it) until you've confirmed the B2 repository has enough history to trust.

## 7. Reading the status files

Both engines write a status JSON under `data/backup-status/`, which lives inside the app's
data volume so it travels with the thing it describes. The app's backups API reads these
with an ordinary file read; [the restore drill](RESTORE-DRILL.md) parses them too.

`data/backup-status/restic.json` (written by `ops/backup/restic-backup.sh`, every run):

| Field | Type | Meaning |
|---|---|---|
| `target` | string | Always `"restic"` |
| `ok` | boolean | `true` if the run completed cleanly, `false` on any failure |
| `started_at` / `finished_at` | string (ISO 8601 UTC) | Run window |
| `duration_seconds` | number | Wall-clock run time |
| `repository` | string | `RESTIC_REPOSITORY_LABEL`, for a human-readable "where does this go" |
| `snapshot_id` | string or `null` | The restic short snapshot ID on success; `null` on failure |
| `error` | string or `null` | The failure reason on failure; `null` on success |

`data/backup-status/litestream.json` (written by `ops/backup/litestream-status.sh`, every
15 minutes):

| Field | Type | Meaning |
|---|---|---|
| `target` | string | Always `"litestream"` |
| `ok` | boolean | `false` if no replica file has been written in the last hour |
| `started_at` | string (ISO 8601 UTC) | When the poller ran, not the replica's age |
| `finished_at` | string or `null` | The newest replica file's **mtime** — deliberately not "now," so a stopped replicator shows as stale rather than falsely fresh |
| `duration_seconds` | number | Always `0` — the poller itself is near-instant |
| `repository` | string | The replica path, `/backup/litestream/evertold` |
| `replica_bytes` | number | Total size of the replica directory |
| `error` | string or `null` | Set when `ok` is `false` |

## 8. What is NOT backed up and why

- **`data/logs`** — churn, and the app already rotates these locally; not worth the
  deduplicator's time.
- **`data/dev-mail`** — dev-only artifact, never present in production.
- **`data/backup-status`** — backing up the record of the backup is circular.
- **`data/pre-migration`** — recreated fresh by every migration run, and the restic
  snapshot already contains the post-migration database; an old pre-migration copy adds
  nothing a restore would need.
- **`data/attachments` IS backed up** — by restic, not by Litestream. It is named here only
  because this is the section people check, and its absence from the exclude list is
  load-bearing rather than accidental. `backend/tests/test_ops_attachment_backup.py` fails if
  an exclude is ever added.

## Verifying the engines

These run on the Docker host (your server), not in pytest — pytest
covers *parsing* these status files (`backend/tests/test_backup_status.py`), and the true
end-to-end proof is [the restore drill](RESTORE-DRILL.md). Run through this checklist after
standing the stack up or after any change to `ops/`:

- [ ] `just compose-check` — prod invocation exits 0; all four services (`app`,
      `cloudflared`, `litestream`, `backup`) resolve.
- [ ] `just compose-check` with `RESTIC_REPOSITORY` unset in `.env` — fails with
      `set RESTIC_REPOSITORY in .env`, not a crash-looping container.
- [ ] `docker compose -f docker-compose.yml -f docker-compose.prod.yml build backup` — image
      builds; `docker run --rm <img> restic version` prints a version.
- [ ] Litestream config accepted: run the pinned image against `ops/litestream.yml` with a
      `-exec true` (or that version's dry-run equivalent) and confirm there's no schema
      error — this is the "silently replicates nothing" guard.
- [ ] `restic-backup.sh` writes status on success — run it in the container against a
      throwaway local repo (`RESTIC_REPOSITORY=/tmp/repo`) with seeded `/data`; exits 0,
      `data/backup-status/restic.json` exists, parses as JSON, `ok` is `true`,
      `snapshot_id` is non-null.
- [ ] `restic-backup.sh` writes status on failure — same, but with `RESTIC_REPOSITORY`
      pointed at an unreachable host; exits non-zero, status file is still written with
      `ok: false` and a non-null `error`. The failure path must never leave a stale green
      file behind.
- [ ] `restic-backup.sh` produces valid JSON even from a quote-bearing error message —
      force an error containing `"`; `jq . data/backup-status/restic.json` still succeeds.
- [ ] `litestream-status.sh` reports a stopped replica correctly — point it at a replica
      directory whose newest file is 3 hours old; `ok` is `false`, `finished_at` is the
      **old** mtime, not the current time.
- [ ] `litestream-status.sh` with no replica directory at all — empty mount; `ok` is
      `false`, `finished_at` is `null`, and the script still exits 0 (it's reporting a
      problem, not itself failing).
- [ ] `GET /api/admin/attachments/integrity` reports `missing_count: 0` after standing the
      stack up.

To bring the full stack up and force a restic run instead of waiting for the 03:15 schedule:

```bash
just prod-up
ls -la data/backup-status/                       # litestream.json appears within 15 min
ls -la "$LITESTREAM_REPLICA_PATH/evertold"       # Litestream is writing
docker compose -f docker-compose.yml -f docker-compose.prod.yml exec backup \
    /opt/backup/restic-backup.sh
cat data/backup-status/restic.json               # ok: true, non-null snapshot_id
docker compose -f docker-compose.yml -f docker-compose.prod.yml exec backup \
    restic snapshots --tag evertold              # the snapshot landed off-site
```

## Example: Synology DSM

How the maintainer's family instance lays this out on a Synology NAS (DSM). Nothing here is
required elsewhere; substitute your own paths.

- **Second disk for the Litestream replica.** The live data sits on volume 1 under the
  deploy folder; the replica goes on a different volume so one dead disk does not take both:
  `LITESTREAM_REPLICA_PATH=/volume2/backup/evertold` (create the folder first in File Station
  or over SSH).
- **restic password file.** `RESTIC_PASSWORD_FILE` points at
  `/volume1/docker/evertold/secrets/restic-password`, readable only by the account that runs
  Container Manager's compose project.
- **Same box.** Both volumes are one physical NAS, so the "same building" risk in section 2
  applies in full; the rest-server machine or the B2 bucket is what covers a dead NAS.
