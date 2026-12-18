# Test-state checkpoints

**Who this is for:** testers and developers. Not needed to run Evertold for a family.

**You need:** a dev checkout, or shell access to a test server running the production stack.

**Time:** seconds per checkpoint.

A checkpoint is a named, verified snapshot of one whole test instance: every table, including
`device_session`, `link_token` and `entry_fts`, so sessions survive a restore. Build a family
through the app, freeze it, break it however a test needs, then revert.

It is **not** a backup. Backups are [`docs/ops/BACKUPS.md`](BACKUPS.md): off-site, automatic and
meant to survive real disasters. A checkpoint is local, manual, named and disposable, and is
deliberately excluded from the restic snapshot.

## 1. On your dev machine

1. `just ckpt-enable` — once, marks this instance as disposable so `restore` doesn't need
   `--force`.
2. Build a family through the app: Steward, Journalers, Viewers, audiences, life facts,
   entries.
3. `just ckpt-save alpha-1 --note "before the invite flow"` — freeze it.
4. Run the test that dirties everything.
5. `just demo-stop` — `restore` wants the database closed (see [Safety](#3-safety)).
6. `just ckpt-restore alpha-1` — back to the frozen state, undoable.
7. `just demo-resume` — servers back up **on the restored database**. Carry on.

> **Getting back in after a restore:** never run plain `just demo` — it wipes and re-seeds the
> database, throwing away the state you just restored. `just demo-resume`
> (`scripts/demo.ps1 -NoSeed`) leaves the database untouched, and the browser lands already
> signed in because sessions ride along inside the checkpoint.

> **Keeping a changed fixture:** `just ckpt-save alpha-1 --overwrite`. The old copy is renamed
> aside, not deleted.

## 2. On a test server

This works on any Linux server you can reach with ssh that runs the production stack
([DEPLOY.md](DEPLOY.md)). Run everything from `$EVERTOLD_HOME/repo`:

```bash
cd "$EVERTOLD_HOME/repo"
dc() { docker compose -f docker-compose.yml -f docker-compose.prod.yml "$@"; }
```

> **If your account cannot reach Docker:** put `sudo` before `docker` in `dc`
> ([DEPLOY.md](DEPLOY.md) § Troubleshooting, permission denied row).

1. Mark it disposable, once:

   ```bash
   dc exec -T -u evertold app python -m evertold.checkpoint enable
   ```

   **Never do this on an instance holding a real family's data.** Undo it with
   `dc exec -T -u evertold app python -m evertold.checkpoint disable` before any real data
   arrives.

2. Save a checkpoint, then list them:

   ```bash
   dc exec -T -u evertold app python -m evertold.checkpoint save baseline --note "before testers start"
   dc exec -T -u evertold app python -m evertold.checkpoint list
   ```

3. Restore (tell testers first — see "What a restore costs testers" below):

   ```bash
   dc stop app
   dc run --rm --entrypoint '' app python -m evertold.checkpoint restore baseline --force
   dc start app
   curl -fsS https://your-hostname.example/api/health
   ```

   Retry the health check for up to 2 minutes: migrations run first. A good answer shows
   `journal_mode` and `schema_revision`.

4. Copy a checkpoint between machines: copy both files of `data/checkpoints/<name>/`
   (`db.sqlite`, `meta.json`) with `scp` into the same path on the other side
   (`backend/data/checkpoints/<name>/` on a dev checkout). Then run
   `dc exec -T -u evertold app python -m evertold.checkpoint show <name>` there, or
   `just ckpt-show <name>` on a dev checkout, to confirm it reads.

All of this is ssh to the server; the Cloudflare Tunnel is not involved.

> **Why `-u evertold`, and why restore runs without it:** the app runs as uid 10001, and a root
> `exec` would create root-owned files in `/data`. Restore runs in a throwaway container as
> root because `/data` may already hold root-owned files an unprivileged restore could not
> replace; the app's next start re-chowns them. `--force` is right there because the
> open-database probe means nothing in a throwaway container.

> **What a restore costs testers:** the app is stopped for the length of the restore
> (seconds), and anyone using it then sees an error; a retry afterward works. Do not restore
> while a tester is mid-entry. The PWA keeps an offline outbox, so an unsynced draft on a
> tester's phone will still try to sync afterward into a database that may not expect it. That
> becomes a flagged conflict copy, not data loss, and it is the reason to announce a restore.

> **"No module named evertold.checkpoint":** the server runs an image older than the
> checkpoint tool. Update it ([UPDATE.md](UPDATE.md)).

### Shortcut from a Windows dev box (optional helper scripts)

`scripts/nas-checkpoint.ps1` wraps section 2 in one command each, using the same ssh settings
as the deploy helper ([UPDATE.md](UPDATE.md#optional-helper-scripts-for-a-windows-pc),
`EVERTOLD_NAS_*` in [CONFIGURATION.md](../CONFIGURATION.md)). Despite the name, it works with
any ssh-reachable Linux server.

```
just nas-deploy                                    # deploy the latest code
just ckpt-nas-save baseline                         # before testers touch it
                                                     # ... testers use the app ...
just ckpt-nas-save bug-repro -Note "invite flow crashes on the second device"
just ckpt-pull bug-repro                            # bring the exact state home
just ckpt-restore bug-repro                         # debug against it locally
                                                     # ... fix, deploy ...
just ckpt-nas-restore baseline                      # give testers a clean slate again
```

| `just` recipe (server) | Underlying command |
|---|---|
| `just ckpt-nas-list [-All]` | `nas-checkpoint.ps1 -Action list [-All]` |
| `just ckpt-nas-save <name> [-Note TEXT] [-Overwrite]` | `nas-checkpoint.ps1 -Action save -Name <name> [-Note TEXT] [-Overwrite]` |
| `just ckpt-nas-restore <name> [-Force]` | `nas-checkpoint.ps1 -Action restore -Name <name> [-Force]` |
| `just ckpt-push <name>` | `nas-checkpoint.ps1 -Action push -Name <name>` |
| `just ckpt-pull <name> [-Overwrite]` | `nas-checkpoint.ps1 -Action pull -Name <name> [-Overwrite]` |

After restarting the container, `ckpt-nas-restore` polls `/api/health` for up to 2 minutes and
prints `journal_mode` and `schema_revision`. If health never confirms, it exits non-zero and
names the log to read. Shorten the wait with `EVERTOLD_NAS_HEALTH_ATTEMPTS` /
`EVERTOLD_NAS_HEALTH_DELAY`.

One-time, to mark the server disposable:

```
powershell -File scripts/nas-checkpoint.ps1 -Action enable -Force
```

## 3. Safety

Two independent guards protect `restore`, since it is the destructive half of this tool:

- **The `.testing-instance` marker.** `restore` refuses on an instance that has never run
  `just ckpt-enable`. `--force` bypasses this one.
- **The open-database probe.** `restore` refuses if something else (typically `just demo`'s
  uvicorn) currently has the database open, since overwriting the file out from under a live
  process leaves that process holding a handle to nothing. `--force` bypasses this one too.
  It is advisory only: WAL mode permits concurrent readers, so a server that happens to be
  idle will not trip it.

`--force` does **not** bypass the schema-revision refusal, the digest check, or the automatic
pre-restore auto-save — none of those are guards against a mistaken restore, they are
guards against a broken one, and no invocation of this tool can turn a restore into something
unrecoverable.

Every restore is undoable: before anything is overwritten, `restore` auto-saves the current
state under a reserved `_pre-restore-<timestamp>` name. `just ckpt-list --all` shows these
internal auto-saves, and restoring one undoes the restore that created it.

## 4. Things to know

### Schema drift

Restoring an older checkpoint runs forward migrations automatically (`--no-migrate` skips
this). Restoring a checkpoint taken by *newer* code than the one currently running is refused
outright — serving it would require a downgrade migration, and
[UPDATE.md § Rolling back](UPDATE.md#rolling-back) states plainly that downgrades are not a
supported path. Check out the matching commit, or re-take the checkpoint under the current
code.

### Where the files live

`<EVERTOLD_DATA_DIR>/checkpoints/<name>/{db.sqlite,meta.json}` — `backend/data/checkpoints/`
on a dev checkout, `./data/checkpoints/` on a server.

Excluded from restic on purpose. Already gitignored, and **must stay so**: a checkpoint's
`db.sqlite` contains real session and claim-token hashes, even in a throwaway test fixture.

### Known properties

- A checkpoint carries the instance id, so restoring one onto a *different* instance changes
  that instance's identity. Fine between two test instances; never do it to a real one.
- `entry_fts` rides along inside the snapshot, so search works immediately after a restore.
  If it ever looks wrong anyway, `just rebuild-index` is the recourse.

## 5. Command reference

| `just` recipe | Underlying command |
|---|---|
| `just ckpt-enable` | `cd backend && uv run python -m evertold.checkpoint enable` |
| `just ckpt-save <name> [--note TEXT] [--overwrite]` | `cd backend && uv run python -m evertold.checkpoint save <name> [--note TEXT] [--overwrite]` |
| `just ckpt-restore <name> [--force] [--no-migrate]` | `cd backend && uv run python -m evertold.checkpoint restore <name> [--force] [--no-migrate]` |
| `just ckpt-list [--all] [--json]` | `cd backend && uv run python -m evertold.checkpoint list [--all] [--json]` |
| `just ckpt-delete <name>` | `cd backend && uv run python -m evertold.checkpoint delete <name>` |
| `just ckpt-show <name>` | `cd backend && uv run python -m evertold.checkpoint show <name>` |

`python -m evertold.checkpoint --help` documents every subcommand's flags in place.
