# Test-state checkpoints

**Who this is for:** testers and maintainers. Not needed to run Evertold for a family.

**You need:** a dev checkout, or the helper scripts below for a remote server.

**Time:** seconds per checkpoint.

## 1. What a checkpoint is, and what it is not

A checkpoint is a **verified snapshot of one whole instance** — every table, including
`device_session`, `link_token`, and `entry_fts`. It is a testing tool: build a family through
the app, freeze that state under a name, break it however a test needs to, then revert.

It is **not** a backup. Backups are [`docs/ops/BACKUPS.md`](BACKUPS.md): Litestream and
restic, off-site, automatic, scheduled, and meant to survive real disasters. A checkpoint is
local, manual, named, and disposable — and is deliberately excluded from the restic snapshot
(see §7).

## 2. The alpha/beta workflow

1. `just ckpt-enable` — once, marks this instance as disposable so `restore` doesn't need
   `--force`.
2. Build a family through the app: Steward, Journalers, Viewers, audiences, life facts,
   entries.
3. `just ckpt-save alpha-1 --note "before the invite flow"` — freeze it.
4. Run the test that dirties everything.
5. `just demo-stop` — `restore` wants the database closed (§5).
6. `just ckpt-restore alpha-1` — back to the frozen state, undoable (see §5).
7. `just demo-resume` — servers back up **on the restored database**. Carry on.

**Never `just demo` to get back in.** A plain `just demo` run starts by wiping and re-seeding
the database, so it would throw away the state you just restored. `just demo-resume`
(`scripts/demo.ps1 -NoSeed`) starts the same two servers and leaves the database untouched.
Sessions ride along inside the checkpoint (§4), so the browser lands already signed in —
the claim links the first `just demo` printed are spent and are not needed.

**"I changed the fixture and want to keep it"**: `just ckpt-save alpha-1 --overwrite`. The old
copy is renamed aside, not deleted — see §5.

## 3. Checkpoints on a remote server (optional helper scripts)

The same tool, run against the remote (NAS) instance where alpha/beta testers are actually using the
app -- `scripts/nas-checkpoint.ps1` drives it over ssh, the same connection parameters
(`EVERTOLD_NAS_*`) as `scripts/nas-deploy.ps1`. Checkpoint *operations* run inside the app
container (that is where the package lives; the host has no `uv`); checkpoint *files* are copied
from the server's `<repo>/data/checkpoints/`, the bind-mounted path, not out of the
container.

**The alpha/beta loop, as a sequence:**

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

**Deploy first.** Every command in this section runs the checkpoint CLI *inside the app
container*, so the NAS must be running an image built from a commit that has the checkpoint
package. Against an older image the CLI fails with `No module named evertold.checkpoint`;
`just nas-deploy` is the fix, not anything about the command you typed.

**One-time setup:** once the NAS is on current code `just ckpt-nas-list` works, but `ckpt-nas-restore` needs the
NAS instance marked disposable once, the same `.testing-instance` marker as the local
workflow (§5):

```
powershell -File scripts/nas-checkpoint.ps1 -Action enable -Force
```

**This must be removed before any real family's data is on the instance.** Either run the
CLI's `disable` in the container (`docker compose ... exec -T -u evertold app python -m
evertold.checkpoint disable`) or delete the marker file directly on the NAS host: `rm <repo>/data/.testing-instance`.

**What a NAS restore costs.** The app container is stopped for the length of the restore
(seconds), and anyone using the app at that moment sees an error -- a retry afterward works.
Do not restore while a tester is mid-entry. And because the PWA keeps an offline outbox
(`docs/ARCHITECTURE.md`'s sync section), an in-flight unsynced draft on a tester's phone will
still try to sync afterward, into a database that may no longer expect it -- that becomes a
flagged conflict copy, not data loss. That is the system working as designed, and it is the
reason to announce a restore rather than surprise people with one.

**How a NAS restore reports its outcome.** After restarting the container, `ckpt-nas-restore`
polls `/api/health` inside the container until the app answers -- up to 2 minutes, the same
budget `scripts/nas-update.sh` allows a fresh deploy, because `compose start` returns before
uvicorn has bound the port and the entrypoint still runs the migration gate first. It prints
`journal_mode` and `schema_revision` on success. If health never confirms, the command exits
non-zero and names the log to read: the restore is unverified, not quietly fine. Shorten the
wait with `EVERTOLD_NAS_HEALTH_ATTEMPTS` / `EVERTOLD_NAS_HEALTH_DELAY` if you would rather see
the failure sooner. The container is left running either way.

**The no-`just` fallback**, for when the dev box is not to hand -- run this directly over ssh,
from inside the NAS repo checkout:

```
cd <repo> && sudo -n /usr/local/bin/docker compose -f docker-compose.yml -f docker-compose.prod.yml \
    exec -T -u evertold app python -m evertold.checkpoint <command> [args...]
```

(`-u evertold` is required: the app runs as uid 10001, and a root exec would create
root-owned files in `/data`. Bare `python` is the project venv's, because the image puts
`/app/.venv/bin` first on `PATH`.)

(`restore` additionally needs the container stopped first and started again after -- see
`scripts/nas-checkpoint.ps1`'s `restore` branch for the exact sequence if doing this by hand.)

**Doing it without the tunnel.** None of this goes through Cloudflare -- it is all ssh on the
LAN, the same channel that deploys code to this machine. If the NAS is not reachable, that is
an ssh/LAN problem, not a tunnel problem -- worth naming, since every other failure with this
app is a tunnel problem.

## 4. Why sessions survive

A checkpoint is the whole database, not an export archive, so after a restore the phone in the
drawer is still signed in as Grandma and the claim links printed earlier still resolve. This is
the reason the format is a full snapshot rather than a content-only export: it is the
difference between a five-second revert and re-claiming on four devices.

## 5. Safety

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

## 6. Schema drift

Restoring an older checkpoint runs forward migrations automatically (`--no-migrate` skips
this). Restoring a checkpoint taken by *newer* code than the one currently running is refused
outright — serving it would require a downgrade migration, and
[`docs/ops/UPDATE.md`](UPDATE.md) §8 states plainly that downgrades are not a supported path.
Check out the matching commit, or re-take the checkpoint under the current code.

## 7. Where the files live

`<EVERTOLD_DATA_DIR>/checkpoints/<name>/{db.sqlite,meta.json}` — `backend/data/checkpoints/`
on the dev box, `./data/checkpoints/` on the NAS host.

Excluded from restic on purpose (§1). Already gitignored, and **must stay so**: a checkpoint's
`db.sqlite` contains real session and claim-token hashes, even in a throwaway test fixture.

## 8. Known properties, not bugs

- A checkpoint carries the instance id, so restoring one onto a *different* instance changes
  that instance's identity. Fine between two test instances; never do it to a real one.
- `entry_fts` rides along inside the snapshot, so search works immediately after a restore.
  If it ever looks wrong anyway, `just rebuild-index` is the recourse.

## 9. Command reference

The NAS has no `just`. Every recipe maps directly to the module invocation underneath it, so
the same operations work by hand over ssh:

| `just` recipe | Underlying command |
|---|---|
| `just ckpt-enable` | `cd backend && uv run python -m evertold.checkpoint enable` |
| `just ckpt-save <name> [--note TEXT] [--overwrite]` | `cd backend && uv run python -m evertold.checkpoint save <name> [--note TEXT] [--overwrite]` |
| `just ckpt-restore <name> [--force] [--no-migrate]` | `cd backend && uv run python -m evertold.checkpoint restore <name> [--force] [--no-migrate]` |
| `just ckpt-list [--all] [--json]` | `cd backend && uv run python -m evertold.checkpoint list [--all] [--json]` |
| `just ckpt-delete <name>` | `cd backend && uv run python -m evertold.checkpoint delete <name>` |
| `just ckpt-show <name>` | `cd backend && uv run python -m evertold.checkpoint show <name>` |

`python -m evertold.checkpoint --help` documents every subcommand's flags in place.

| `just` recipe (NAS) | Underlying command |
|---|---|
| `just ckpt-nas-list [-All]` | `nas-checkpoint.ps1 -Action list [-All]` |
| `just ckpt-nas-save <name> [-Note TEXT] [-Overwrite]` | `nas-checkpoint.ps1 -Action save -Name <name> [-Note TEXT] [-Overwrite]` |
| `just ckpt-nas-restore <name> [-Force]` | `nas-checkpoint.ps1 -Action restore -Name <name> [-Force]` |
| `just ckpt-push <name>` | `nas-checkpoint.ps1 -Action push -Name <name>` |
| `just ckpt-pull <name> [-Overwrite]` | `nas-checkpoint.ps1 -Action pull -Name <name> [-Overwrite]` |
