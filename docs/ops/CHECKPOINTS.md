# Test-state checkpoints

## 1. What a checkpoint is, and what it is not

A checkpoint is a **verified snapshot of one whole instance** — every table, including
`device_session`, `link_token`, and `entry_fts`. It is a testing tool: build a family through
the app, freeze that state under a name, break it however a test needs to, then revert.

It is **not** a backup. Backups are [`docs/ops/BACKUPS.md`](BACKUPS.md): Litestream and
restic, off-site, automatic, scheduled, and meant to survive real disasters. A checkpoint is
local, manual, named, and disposable — and is deliberately excluded from the restic snapshot
(see §6).

## 2. The alpha/beta workflow

1. `just ckpt-enable` — once, marks this instance as disposable so `restore` doesn't need
   `--force`.
2. Build a family through the app: Steward, Journalers, Viewers, audiences, life facts,
   entries.
3. `just ckpt-save alpha-1 --note "before the invite flow"` — freeze it.
4. Run the test that dirties everything.
5. `just demo-stop` — `restore` wants the database closed (§4).
6. `just ckpt-restore alpha-1` — back to the frozen state, undoable (see §4).
7. `just demo-resume` — servers back up **on the restored database**. Carry on.

**Never `just demo` to get back in.** A plain `just demo` run starts by wiping and re-seeding
the database, so it would throw away the state you just restored. `just demo-resume`
(`scripts/demo.ps1 -NoSeed`) starts the same two servers and leaves the database untouched.
Sessions ride along inside the checkpoint (§3), so the browser lands already signed in —
the claim links the first `just demo` printed are spent and are not needed.

**"I changed the fixture and want to keep it"**: `just ckpt-save alpha-1 --overwrite`. The old
copy is renamed aside, not deleted — see §4.

## 3. Why sessions survive

A checkpoint is the whole database, not an export archive, so after a restore the phone in the
drawer is still signed in as Grandma and the claim links printed earlier still resolve. This is
the reason the format is a full snapshot rather than a content-only export: it is the
difference between a five-second revert and re-claiming on four devices.

## 4. Safety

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

## 5. Schema drift

Restoring an older checkpoint runs forward migrations automatically (`--no-migrate` skips
this). Restoring a checkpoint taken by *newer* code than the one currently running is refused
outright — serving it would require a downgrade migration, and
[`docs/ops/UPDATE.md`](UPDATE.md) §8 states plainly that downgrades are not a supported path.
Check out the matching commit, or re-take the checkpoint under the current code.

## 6. Where the files live

`<EVERTOLD_DATA_DIR>/checkpoints/<name>/{db.sqlite,meta.json}` — `backend/data/checkpoints/`
on the dev box, `./data/checkpoints/` on the NAS host.

Excluded from restic on purpose (§1). Already gitignored, and **must stay so**: a checkpoint's
`db.sqlite` contains real session and claim-token hashes, even in a throwaway test fixture.

## 7. Known properties, not bugs

- A checkpoint carries the instance id, so restoring one onto a *different* instance changes
  that instance's identity. Fine between two test instances; never do it to a real one.
- `entry_fts` rides along inside the snapshot, so search works immediately after a restore.
  If it ever looks wrong anyway, `just rebuild-index` is the recourse.

## 8. Command reference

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
