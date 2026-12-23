# Backing up Evertold

**Who this is for:** whoever runs the server.

**You need:** [DEPLOY.md](DEPLOY.md) done, a second physical disk, and a second machine or a B2/S3 account.

**Time:** about an hour, once.

- Your family's memories live in `$EVERTOLD_HOME/repo/data/` (the database and the
  `attachments` folder). Until this page is done once, that is the only copy.
- This page sets up two automatic copies; [the restore drill](RESTORE-DRILL.md) then proves
  they restore. Until that drill has run green once, treat the copies as unverified.
- These backups are not [test-state checkpoints](CHECKPOINTS.md): checkpoints are local, disposable snapshots, deliberately excluded from this backup.

## 1. What protects your memories

| Layer | Survives | Does NOT survive |
|---|---|---|
| Live `data/` on the server's first disk | Nothing — it's the only copy | Anything |
| Litestream replica on a second physical disk | A bad migration, a corrupted database file, an accidental delete of the live copy | A dead server, fire, or theft (both disks are in the same box) |
| restic on another machine you own | A dead server | A house fire or theft (both machines are in the same building) |

Litestream is the *fast-recovery* layer: worst case, seconds of loss, and a restore is a
file copy. restic is the *off-site* layer: it survives losing the server entirely, at the cost
of restoring from whatever the last daily snapshot caught (worst case, just under 24h of
loss).

Litestream copies the database only; photos and recordings are in the restic copy.
[Restoring for real](RESTORE-DRILL.md#5-restoring-for-real-not-a-drill) covers what that
means on the day.

## 2. Set up the off-site copy (once)

Do this once. Pick a route:

- **Route A — a `rest-server` on another machine you own** (a PC, a mini-PC, a second
  server). Free, but it is in your building unless you put it at a relative's house.
- **Route B — a Backblaze B2 or S3 bucket.** About the cost of a coffee a year; off-site by
  default. Set it up under [Route B](#route-b-a-cloud-bucket).

### Route A: rest-server on another machine

On the machine that will host the restic repository (`<backup-host>` below):

1. **Download `rest-server`.** It's a single Go binary — grab the latest release for that
   machine's OS from the [restic/rest-server releases page](https://github.com/restic/rest-server/releases)
   and put it somewhere durable.
2. **Create a data directory** for the repositories, on a disk with room to grow.
3. **Create the password file.** rest-server authenticates with an htpasswd file. Generate a
   bcrypt entry for the user `evertold` without installing Apache, using Docker (pick a long
   random password of letters and numbers only, since it goes inside a URL; do not reuse
   the restic repository password):
   ```
   docker run --rm httpd:2.4-alpine htpasswd -nbB evertold <password>
   ```
   Save the single output line as the `.htpasswd` file beside the binary.
4. **Run it by hand** to confirm it starts, with `--private-repos` so the `evertold` user is
   confined to `/evertold/`:
   ```
   rest-server --path <data directory> --listen :8000 --htpasswd-file <path to .htpasswd> --private-repos
   ```
   Append-only mode is **not** used: the daily `restic forget --prune`
   (`ops/backup/restic-backup.sh`) needs delete rights, and restic itself does not enforce
   append-only; only the server can. The credential is what keeps other LAN devices from
   deleting the only off-site copy. Residual risk: credentials cross the LAN in plain HTTP.
   Snapshot contents stay encrypted client-side, so a sniffer could delete but not read.
5. **Keep it running as a service** (systemd, launchd, Task Scheduler — whatever that
   machine uses) so it survives reboots without anyone logged in, and allow TCP 8000 from
   the server's address only (private network, never the public internet).
6. Continue at [the repository password](#the-repository-password-and-restic_repository-both-routes),
   then [what to put in `.env`](#what-to-put-in-env-both-routes) on the server.

### If the backup machine is a Windows PC

Route A, step by step, for a Windows PC.

1. **Download `rest-server`.** It's a single Go binary — grab the latest Windows release
   from the [restic/rest-server releases page](https://github.com/restic/rest-server/releases)
   and place it somewhere durable, e.g. `C:\rest-server\rest-server.exe`.
2. **Create the data directory**: `C:\restic-repos`.
3. **Create the password file.** Generate the bcrypt entry with the Docker Desktop already
   on that PC (pick a long random password of letters and numbers only, since it goes
   inside a URL; do not reuse the restic repository password):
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
   not used — see step 4 of Route A above. Stop it with Ctrl+C once you've confirmed it listens.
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
7. Continue at [the repository password](#the-repository-password-and-restic_repository-both-routes),
   then [what to put in `.env`](#what-to-put-in-env-both-routes) on the server.

### Route B: a cloud bucket

A Backblaze B2 bucket takes the place of the rest-server machine, and it is off-site by
default. Using it is a two-line `.env` change — no script changes, because the repository
location is the only thing that differs to restic:

```
RESTIC_REPOSITORY=b2:<your-bucket-name>:/
RESTIC_REPOSITORY_LABEL=Backblaze B2
```

Plus the two B2 application key environment variables restic expects
(`B2_ACCOUNT_ID` / `B2_ACCOUNT_KEY`), added the same way as any other secret in `.env`.
The first run against the repository calls `restic init` automatically — but note this
starts a **new, empty** repository.

> **Moving from route A later:** a new bucket does not migrate existing snapshots from the
> old repository. Keep the old repository around (or cold-copy it) until you've confirmed
> the B2 repository has enough history to trust.

Then continue at [the repository password](#the-repository-password-and-restic_repository-both-routes),
then [what to put in `.env`](#what-to-put-in-env-both-routes).

### When the backup runs

- The sidecar tries at :15 past every hour (in the container's `TZ`).
- Once a snapshot succeeds, it skips until about 20 hours have passed.
- If a `rest:` host is off, it logs one line and tries again the next hour, without marking
  the backup failed. A host name the server can't resolve looks the same as "off", so a
  typo there shows up only as the 36-hour warning below; a manual run reports it.
- The backup machine therefore only needs to be on for some hour of the day, not at a fixed
  time.
- The Steward screen warns after 36 hours without a success
  (`EVERTOLD_BACKUP_RESTIC_STALE_HOURS`).
- Running the script by hand always backs up.
- A run that is cut off can leave a lock in the repository. A later run removes it. If the
  container was recreated in between, that happens once the lock is 30 minutes old.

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
   The user and password must match `.htpasswd`. Route B: the `b2:` value from
   [Route B](#route-b-a-cloud-bucket).

The `backup` sidecar's first run calls `restic init` automatically when it finds no
repository at that path — no manual `restic init` step is needed.

### What to put in `.env` (both routes)

Open the server's `.env` (copy from `.env.example` if you have none) and set these four
keys. Everything else in the backup block has a working default.

| Key | Set it to |
|---|---|
| `RESTIC_REPOSITORY` | Route A: `rest:http://evertold:<htpasswd password>@<backup-host>:8000/evertold/`. Route B: `b2:<your-bucket-name>:/`. |
| `RESTIC_REPOSITORY_LABEL` | Free text shown on the Steward's backups screen, e.g. `backup machine (rest-server)`. |
| `RESTIC_PASSWORD_FILE` | Path to the file holding the repository password you generated above. Create the file first. |
| `LITESTREAM_REPLICA_PATH` | A folder on a **different physical disk** from `data/`. Create it first. |

Route B also needs `B2_ACCOUNT_ID` and `B2_ACCOUNT_KEY` (see [Route B](#route-b-a-cloud-bucket)).

Two passwords are in play on Route A, and they are different: the **htpasswd password**
goes inside `RESTIC_REPOSITORY`; the **repository password** goes in the file
`RESTIC_PASSWORD_FILE` points at. If you changed the port from 8000, change it here too.

> **If the server reaches the backup machine over Tailscale:** put the backup machine's
> Tailscale IP (`100.x.y.z`, from `tailscale status`) in `RESTIC_REPOSITORY`, not its
> `*.ts.net` name. On some hosts (Synology's Tailscale package, for one) the server's own
> DNS never resolves MagicDNS names, so the backup can't find the host. The IP stays the
> same wherever the backup machine is.

Then restart the stack so the `backup` container picks the values up.

## 3. Check it is working

`/admin/backups` on the Steward screen shows both copies green once each has run. Litestream
reports within 15 minutes; restic reports after its first run.

To force a first off-site copy instead of waiting for the next hourly attempt, run this **on
the server, from the deploy folder** (the one holding `.env` and `data/`). The steps are the
same for Route A and Route B; only the repository in `.env` differs.

The stack starts against that folder's own `./data`, so what gets backed up is whatever is in
`data/` there. It also needs `CLOUDFLARE_TUNNEL_TOKEN` set in `.env`. If the stack is already
running, skip the first command. `just prod-up` is only shorthand for it; a server without
`just` (a Synology NAS, for one) runs the `docker compose` line directly. Over SSH,
prefix `docker` with `sudo` if your account isn't allowed to run it.

```bash
docker compose $(bash scripts/prod-compose-args.sh) up -d
ls -la data/backup-status/                       # litestream.json appears within 15 min
ls -la <LITESTREAM_REPLICA_PATH>/evertold        # Litestream is writing (the path from .env)
docker compose $(bash scripts/prod-compose-args.sh) exec backup \
    /opt/backup/restic-backup.sh
cat data/backup-status/restic.json               # ok: true, non-null snapshot_id
docker compose $(bash scripts/prod-compose-args.sh) exec \
    -e RESTIC_PASSWORD_FILE=/run/secrets/restic-password backup \
    restic snapshots --tag evertold              # the snapshot landed in the repository
```

(The last command sets `RESTIC_PASSWORD_FILE` itself because only the backup script sets it;
a bare `restic` in the container has no password.)

**Rehearsing on a PC that is not the server:** that works, but it backs up that PC's
`data/` (test data), not the family's. Point `RESTIC_REPOSITORY` at a throwaway repository
for the rehearsal, never at the real one, so test snapshots don't mix into the family's
history.

Finally, `GET /api/admin/attachments/integrity` should report `missing_count: 0`.

## 4. The same-building risk

If the backup machine sits in the same building as the server, a house fire, flood, or
burglary takes out both the live data and the "off-site" restic repository at once. This is
a deliberate, accepted risk for a family-scale, zero-cost setup — not an oversight. (A
bucket in the cloud, [route B](#route-b-a-cloud-bucket), removes it.)

Three mitigations ship with it:

1. **The Steward's backups screen** (`/admin/backups`) shows a loud warning when the backup machine hasn't
   contacted the repository recently — a sleeping or unplugged machine is caught within a
   day, not discovered during an actual disaster.
2. **A quarterly cold-copy step** (in the [restore drill](RESTORE-DRILL.md#4-every-quarter)):
   every few months, copy the restic repository to an external drive and store it somewhere
   else — a relative's house, a safe-deposit box, anywhere not the server's building.
3. **Route B** ([a cloud bucket](#route-b-a-cloud-bucket)) removes the same-building risk
   entirely, for about the cost of a coffee a year, whenever it's worth doing.

## Reference

### Retention policy

The daily job (`ops/backup/restic-backup.sh`) runs `restic forget` with:

```
--tag evertold --group-by tags
--keep-daily 7 --keep-weekly 5 --keep-monthly 12 --keep-yearly 3
```

- **Daily**: the most recent 7 daily snapshots are kept in full.
- **Weekly**: one snapshot per week for the last 5 weeks (once a day-snapshot ages out of
  the daily window, the week's remaining representative survives here).
- **Monthly**: one per month for the last 12 months.
- **Yearly**: one per year for the last 3 years.

Worked example, one year in: roughly 7 dailies (this week) + 5 weeklies (this month and
change) + 11 monthlies (older than 5 weeks, within the year) + 1 yearly (the year mark) —
about 24 snapshots kept, not 365. `--prune` reclaims the disk space of everything `forget`
marked unreachable, so the repository's size tracks the kept set, not the daily count.

The rules apply to all snapshots tagged `evertold` together, whichever host name they carry.
New snapshots always use the host name `evertold`. Older ones may show a random container name;
they age out under the same rules.

### Cost

| Target | Setup | Recurring | Notes |
|---|---|---|---|
| Litestream → second disk | $0 | $0 | Uses existing disk |
| restic → another machine you own | $0 | $0 (power) | Same building as the server unless you place it elsewhere. |
| restic → Backblaze B2 | $0 | ~$0.006/GB/mo (≈$0.01–0.10/mo at family scale); egress free up to 3× stored | Route B, if the same-building risk ever bites |
| Quarterly external drive | ~$60 one-off | $0 | The third leg; manual, in the restore-drill checklist |

### Reading the status files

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
| `error` | string or `null` | On failure, the step that failed plus restic's own reason (its `Fatal:` line, URL passwords masked), e.g. `could not open the repository: Fatal: wrong password or no key found`; `null` on success |

`data/backup-status/litestream.json` (written by `ops/backup/litestream-status.sh`, every
15 minutes):

| Field | Type | Meaning |
|---|---|---|
| `target` | string | Always `"litestream"` |
| `ok` | boolean | `false` if a database change has not reached the replica within 5 minutes, there is no replica yet, or the database file is missing |
| `started_at` | string (ISO 8601 UTC) | When the poller ran, not the replica's age |
| `finished_at` | string or `null` | The poll time when the replica is confirmed caught up ("verified in sync now"), otherwise the newest replica file's **mtime**. Either way a stopped poller or a stopped replicator ages into stale. An idle database is not a fault: Litestream writes nothing when nothing changes |
| `duration_seconds` | number | Always `0` — the poller itself is near-instant |
| `repository` | string | The replica path, `/backup/litestream/evertold` |
| `replica_bytes` | number | Total size of the replica directory |
| `error` | string or `null` | Set when `ok` is `false` |

### What is NOT backed up and why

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

### How attachments are stored

Blobs live at `data/attachments/`, named by the sha256 of their contents and sharded two
levels deep. They are immutable and never deleted, so a snapshot's attachment tree only ever
grows and restic's deduplicator never re-uploads a file it has seen before.
`data/attachments/incoming/` holds momentary partial uploads; being caught mid-write in a
snapshot is harmless, since only a completed file is ever named by its digest.

**Watch item:** the `backup` container is capped at 512 MB and restic's deduplicator is the
memory-hungriest thing in the stack — media will push it, and raising the cap is a deliberate
ops decision to make when the daily job first reports pressure, not something to do
pre-emptively.

## On a Synology NAS

One way to lay this out on a Synology NAS. Substitute your own paths.

- **Second disk for the Litestream replica.** The live data sits on volume 1 under the
  deploy folder; the replica goes on a different volume so one dead disk does not take both:
  `LITESTREAM_REPLICA_PATH=/volume2/backup/evertold` (create the folder first in File Station
  or over SSH).
- **restic password file.** `RESTIC_PASSWORD_FILE` points at
  `/volume1/docker/evertold/secrets/restic-password`, readable only by the account that runs
  Container Manager's compose project.
- **Same box.** Both volumes are one physical NAS, so the [same-building risk](#4-the-same-building-risk)
  applies in full; the rest-server machine or the B2 bucket is what covers a dead NAS.
