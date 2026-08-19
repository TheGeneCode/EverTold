## Notes for future plans (from Phase 3)

- Public API is exactly: `save(name, *, note=None, overwrite=False)`,
  `restore(name, *, force=False, migrate=True)`, `delete(name) -> Path`,
  `list_checkpoints(*, include_internal=False) -> list[CheckpointMeta]`,
  `enable_testing_instance()/disable_testing_instance()/is_testing_instance()`,
  `checkpoint_root()/checkpoint_path(name)`. Exceptions: `CheckpointError`,
  `CheckpointCorruptError`, `CheckpointExistsError`, `CheckpointNotFoundError`,
  `InvalidCheckpointNameError`, `RefusedToRestoreError` — all importable from
  `evertold.checkpoint`. `restore`'s schema-revision guard is never bypassed by `--force`;
  only the `.testing-instance` marker guard is. The CLI's `--force` flag should say so in
  `--help`, not just let the exception message explain it after the fact.
- A checkpoint directory is not always exactly `{db.sqlite, meta.json}`: the very first
  read-only open of a snapshot (which `save` itself performs, for the integrity check) leaves
  behind an empty `db.sqlite-wal` / `db.sqlite-shm` sidecar, because `.backup()` copies the WAL
  journal-mode flag from the live db's header. Harmless (0 bytes, ignored by sha256/restore),
  but the restic exclude list and any doc describing checkpoint contents should exclude the
  whole `checkpoints/` directory rather than name specific files.
- Known, deliberately-unfixed limitation: `save(name, overwrite=False)` has a TOCTOU race under
  concurrent callers — two simultaneous `save()`s with the same new name can both pass the
  existence check before either finishes its (slow) snapshot, so neither raises
  `CheckpointExistsError`. No data loss (the loser's checkpoint survives renamed aside as
  `_replaced-*`), but the "refuses to clobber" contract only holds for sequential callers.
  Worth a one-line callout in the runbook if the CLI could plausibly be invoked twice at once
  (e.g. two `just` recipes racing), otherwise not worth a design change at this size.
- `alembic/env.py::run_migrations_online()` had a real pre-existing bug (fixed in Phase 3, not
  a Phase 3 addition): it never called `connectable.dispose()`, which leaked a pooled
  connection and, on Windows specifically, kept an OS-level lock on the `-wal` file alive for
  the rest of the process. Fixed with `try/finally: connectable.dispose()`. Not expected to
  affect this phase, but if any future Windows-dev-machine flakiness involves a file staying
  locked after a migration, check for the same leak pattern elsewhere before assuming it's new.

# Plan: NAS Testing Loop & State Checkpoints — Phase 4: Checkpoint CLI, recipes and docs

## Phase Context

Phase 4 of 5. Phase 3 built `evertold.checkpoint` — verified snapshot save, guarded reversible
restore, list, delete — but nothing outside Python can reach it. This phase puts a CLI on it,
wraps that in `just` recipes beside the existing `demo` ones, excludes checkpoints from the
off-site backup, and writes the runbook that makes the whole workflow usable by someone who has
not read the code.

Run after `nas-testing-checkpoints-phase-03.md` is complete and all its tests pass.
Strategy index: `plans/nas-testing-checkpoints/strategy-nas-testing-checkpoints.md`.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| The module this CLI drives | `backend/src/evertold/checkpoint/` (phase 3) |
| argparse CLI shape, `logging.basicConfig(level=INFO, format="%(message)s")`, refuse-then-`sys.exit(1)` | `backend/src/evertold/demo_seed/__main__.py` |
| A second CLI in this codebase with subcommands and an `argv` parameter for testing | `backend/src/evertold/ops/manifest.py:205` (`main(argv: list[str] | None = None) -> int`) |
| Recipe style, and `*args` pass-through to a module | `justfile` recipes `demo-seed`, `rebuild-index` |
| restic exclude list to extend | `ops/backup/restic-backup.sh:56-61` |
| Doc voice and structure for an ops runbook | `docs/ops/UPDATE.md` |
| Where env vars are documented, comment-above-the-key rule | `.env.example` |

## Approach

The CLI follows `ops/manifest.py`'s shape, not `demo_seed/__main__.py`'s: `main(argv=None) -> int`
with subparsers, so every subcommand is directly testable by calling `main([...])` and asserting
the return code, without `subprocess` or `SystemExit` gymnastics. `demo_seed`'s conventions still
apply for everything else — plain-message logging, a printed table, `--force` on the destructive
verb, and a non-zero exit with a human sentence rather than a traceback when a guard refuses.

Checkpoints get excluded from restic in the same step, because they land under `data_dir` and
would otherwise ride into off-site backup storage forever. That is the correct place for
memories and the wrong place for test fixtures, and the exclude list already exists three lines
from where it needs to go.

## Implementation Steps

### Step 1 — `backend/src/evertold/checkpoint/__main__.py`

**Model:** sonnet — a new file modeled on a named analogous CLI, fully specified, with every path covered by a named test.

```
Usage: python -m evertold.checkpoint <command> [options]

  save <name>       [--note TEXT] [--overwrite]
  restore <name>    [--force] [--no-migrate]
  list              [--all] [--json]
  delete <name>
  enable            mark this instance as a testing instance (allows restore without --force)
  disable           remove that mark
  show <name>       print one checkpoint's metadata
```

Structure:

- `_parse_args(argv)` — `argparse.ArgumentParser(prog="python -m evertold.checkpoint", description=...)`
  with `add_subparsers(dest="command", required=True)`. Each subparser gets a `help=` string that
  reads as a sentence, since `--help` is the only documentation most invocations will get.
- `main(argv: list[str] | None = None) -> int` — `logging.basicConfig(level=logging.INFO, format="%(message)s")`,
  dispatch to a `_cmd_*` function per subcommand.
- A single `try/except CheckpointError as exc:` wrapper around the dispatch that prints
  `str(exc)` to `sys.stderr` and returns `1`. Every guard in phase 3 raises a `CheckpointError`
  subclass with a message written for a human, so this is the only error handling needed and a
  traceback never reaches the terminal for an expected refusal.
- `if __name__ == "__main__": sys.exit(main())`.

Per-command behaviour:

- **`save`** — calls `checkpoint.save(name, note=args.note, overwrite=args.overwrite)`, then prints
  the one-line summary produced by the shared `_format_row` helper below, plus the absolute path.
- **`restore`** — calls `checkpoint.restore(name, force=args.force, migrate=not args.no_migrate)`.
  On success print, in this order: what was restored (name + its `created_at` in local time), the
  name of the `_pre-restore-*` auto-checkpoint that now holds the previous state, and the
  one-line reminder that **the app must be stopped during a restore** (see Step 3's guard). The
  auto-checkpoint name is the single most important thing on screen — it is the undo — so it must
  not be the last line lost above a scrollback.
- **`list`** — `checkpoint.list_checkpoints(include_internal=args.all)`. With `--json`, dump a
  JSON array of the metas (reuse `meta.to_json`'s serialization by building
  `[json.loads(to_json(m)) for m in metas]`, so there is exactly one serializer). Without, print
  a fixed-width table: `NAME`, `SAVED` (local time, `%Y-%m-%d %H:%M`), `REV` (first 8 chars),
  `ENTRIES`, `PEOPLE`, `SIZE` (MiB, 1 decimal), `NOTE` (truncated to 40 chars). Print
  `"No checkpoints yet. Build some state in the app, then: just ckpt-save <name>"` when empty —
  an empty table teaches nothing.
- **`delete`** — calls `checkpoint.delete(name)` and prints where it was moved to, explicitly
  saying it was renamed rather than removed and will be pruned later.
- **`enable` / `disable`** — call the marker helpers and print the marker path. `enable` also
  prints a one-line warning that this marks the instance as disposable and should never be run
  against a real family's database.
- **`show`** — `read_meta` for one name, printed as the same JSON `list --json` produces.

`_format_row(meta) -> str` is shared by `save`, `list` and `show` so the columns cannot drift
apart.

### Step 2 — `justfile` recipes

**Model:** sonnet — small but the comments carry the safety reasoning, and the arg-passing shape must match the existing `demo-seed` recipe exactly.

Append after the existing `demo-stop` recipe (checkpoints belong next to the demo tooling — they
are the same category of thing, and someone reading the file will look there):

```just
# --- Test-state checkpoints -------------------------------------------------------------
# A checkpoint is a verified snapshot of the WHOLE local instance: people, journals, entries,
# facts, audiences AND device sessions — so after `ckpt-restore` every persona is still signed
# in on every device. Build state through the app, freeze it, break it, revert. Not a backup:
# `docs/ops/BACKUPS.md` owns backups. See docs/ops/CHECKPOINTS.md.

# Mark this instance as disposable so `ckpt-restore` will overwrite it without --force.
# NEVER run this against a real family's database.
ckpt-enable:
    cd backend && uv run python -m evertold.checkpoint enable

# Save the current state under a name: `just ckpt-save alpha-1 --note "before the invite flow"`
ckpt-save name *args:
    cd backend && uv run python -m evertold.checkpoint save {{name}} {{args}}

# Revert to a named checkpoint. Always auto-saves the current state first (as _pre-restore-*),
# so this is undoable. Stop `just demo` first — the API must not hold the database open.
ckpt-restore name *args:
    cd backend && uv run python -m evertold.checkpoint restore {{name}} {{args}}

# List saved checkpoints, newest first. `just ckpt-list --all` also shows the internal
# _pre-restore-* auto-saves, which is where an accidental restore is undone from.
ckpt-list *args:
    cd backend && uv run python -m evertold.checkpoint list {{args}}

# Retire a checkpoint. Renames it aside rather than deleting; pruned automatically later.
ckpt-delete name:
    cd backend && uv run python -m evertold.checkpoint delete {{name}}

# One named checkpoint's metadata as JSON.
ckpt-show name:
    cd backend && uv run python -m evertold.checkpoint show {{name}}
```

### Step 3 — Guard against restoring under a running server

**Model:** opus — a lock-file lifetime decision; a guard that leaves a stale lock behind is worse than no guard, because it blocks the operation it was meant to protect.

A restore that runs while `just demo`'s uvicorn is up leaves that process holding a handle to a
file that no longer exists (POSIX) or fails the rename outright (Windows). Phase 3's `restore`
cannot detect this from inside the same interpreter, so add a **best-effort** check to the CLI's
`restore` command, in `__main__.py` — not in `store.py`, which must stay a pure library:

- Before calling `checkpoint.restore`, attempt to open the settings' `EVERTOLD_PUBLIC_BASE_URL`
  host — no. Simpler and dependency-free: attempt an **exclusive open** of the database file with
  `sqlite3.connect(db_path, timeout=0)` followed by `BEGIN EXCLUSIVE` and immediate `ROLLBACK`.
  A live uvicorn holding a WAL read transaction makes this raise `sqlite3.OperationalError`
  ("database is locked").
- On that error, print the refusal — *"Something else has the database open (is `just demo` still
  running?). Stop it first: `just demo-stop`."* — and return `1`.
- `--force` bypasses this check specifically, for the case where the lock is a stale reader.
  Say so in the message.
- Always close the probe connection in a `finally`. **Do not** hold it across the restore: the
  probe must not itself become the process that blocks the rename it was checking for. This is
  the whole reason it is a probe and not a lock.

Note in a comment that this is advisory: WAL mode permits concurrent readers, so a server that
happens to be idle will not trip it. The probe catches the common case (an active dev server) and
the phase-5 NAS wrapper catches the rest by stopping the container outright.

### Step 4 — Exclude checkpoints from off-site backup

**Model:** haiku — a one-line addition to an existing list, plus its test.

In `ops/backup/restic-backup.sh`, add to the existing exclude block:

```sh
    --exclude '/data/checkpoints' \
```

Place it after `--exclude '/data/pre-migration'` and extend the block's leading comment (or add
one line above the excludes) explaining the rule: off-site backup storage is for memories.
`pre-migration` copies and `checkpoints` are both locally-reproducible operational artifacts, and
paying to replicate a test fixture offsite forever is the kind of quiet cost that is never noticed
until the bill.

If `backend/tests/` has a test asserting on the restic exclude list, extend it. If not, add
`test_restic_excludes_checkpoints` to `backend/tests/test_backup_status.py` (or
`test_ops_compose.py`, whichever already reads `ops/backup/` files) asserting the script text
contains `--exclude '/data/checkpoints'`.

### Step 5 — `.env.example` and `README.md`

**Model:** haiku — documentation edits with fully specified content.

1. `.env.example` — add near `EVERTOLD_DATA_DIR`, comment **above** the key per the dotenv rule:

   ```
   # Where named test-state checkpoints are written. Defaults to a `checkpoints/` directory
   # inside EVERTOLD_DATA_DIR, which keeps them on the same volume as the database (so the
   # restore rename is atomic) and inside the NAS bind mount. Leave unset unless you have a
   # reason. Checkpoints are a testing tool, not a backup — see docs/ops/BACKUPS.md.
   EVERTOLD_CHECKPOINT_DIR=
   ```

2. `README.md` — in whatever section already documents `just demo` / `just demo-seed`, add a short
   **Test-state checkpoints** subsection: the four-line workflow (`just ckpt-enable`, build state
   in the app, `just ckpt-save alpha-1`, `just ckpt-restore alpha-1`), one sentence that the
   snapshot includes device sessions so no re-claiming is needed after a revert, and a link to
   `docs/ops/CHECKPOINTS.md`.

### Step 6 — `docs/ops/CHECKPOINTS.md`

**Model:** sonnet — a new runbook; the safety sections need judgment about what a reader must be told before they run a destructive command.

New file. Structure, in this order:

1. **What a checkpoint is, and what it is not.** A verified snapshot of one whole instance —
   every table, including `device_session`, `link_token` and `entry_fts`. It is a testing tool.
   It is **not** a backup: backups are `docs/ops/BACKUPS.md` (litestream + restic, off-site,
   automatic, for memories). A checkpoint is local, manual, named, and disposable.
2. **The alpha/beta workflow.** The whole point, as a numbered sequence: `just ckpt-enable` once →
   build a family through the app (Steward, Journalers, Viewers, audiences, life facts, entries)
   → `just ckpt-save alpha-1 --note "..."` → run the test that dirties everything →
   `just ckpt-restore alpha-1` → carry on. Add the "I changed the fixture and want to keep it"
   variant: `just ckpt-save alpha-1 --overwrite`, noting the old copy is renamed aside, not
   deleted.
3. **Why sessions survive.** One paragraph: the snapshot is the whole database, so after a
   restore the phone in the drawer is still signed in as Grandma and the claim links printed
   earlier still resolve. This is the reason the format is a snapshot rather than an export
   archive, and it is the difference between a five-second revert and re-claiming on four
   devices.
4. **Safety.** The two guards, why each exists, and exactly what `--force` does and does not
   bypass — it bypasses the `.testing-instance` marker and the open-database probe; it does
   **not** bypass the schema-revision refusal, the digest check, or the automatic pre-restore
   auto-save. State plainly: every restore is undoable, and `just ckpt-list --all` shows the
   `_pre-restore-*` entry to undo it from.
5. **Schema drift.** Restoring an older checkpoint migrates forward automatically. Restoring one
   taken by newer code is refused, because downgrade migrations are not a supported path
   (`docs/ops/UPDATE.md` §8) — check out the matching commit, or re-take the checkpoint.
6. **Where the files live.** `<EVERTOLD_DATA_DIR>/checkpoints/<name>/{db.sqlite,meta.json}`;
   `backend/data/checkpoints/` on the dev box, `./data/checkpoints/` on the NAS host. Excluded
   from restic on purpose. Already gitignored, and **must stay so**: a snapshot contains session
   and claim-token hashes.
7. **Known properties, not bugs.** A checkpoint carries the instance id (`instance.py`), so
   restoring one onto a different instance changes that instance's identity — fine between two
   test instances, never do it to a real one. And `entry_fts` rides along inside the snapshot, so
   search works immediately after a restore; `just rebuild-index` is the recourse if it ever
   looks wrong.
8. **A table of every command**, mapping `just` recipe → underlying module invocation, so the NAS
   (which has no `just`) can run the same operations by hand. Phase 5 links here.

Cross-link: add a one-line pointer to `docs/ops/CHECKPOINTS.md` from `docs/ops/BACKUPS.md` under a
"not to be confused with" note, and from `docs/ops/UPDATE.md`'s intro. Conflating the two is the
one misunderstanding that could get a family's data overwritten.

## Tests

New file `backend/tests/test_checkpoint_cli.py`, calling `main([...])` directly and using the
`instance` fixture from `test_checkpoint_store.py` (import it, or lift it to `conftest.py` if
importing across test modules is awkward — prefer lifting, since phase 5 will want it too).
`capsys` captures output.

| Test name | Setup | Expected result |
|---|---|---|
| `test_cli_save_then_list` | `instance`, `main(["enable"])`, `main(["save", "alpha-1"])` | Both return `0`; `main(["list"])` output contains `alpha-1` |
| `test_cli_list_empty_prints_hint` | `instance`, no saves | Returns `0`; output mentions `ckpt-save`, and no table header noise |
| `test_cli_list_json_is_parseable` | Two saves, `main(["list", "--json"])` | `json.loads(captured)` is a 2-element list; each element has `name`, `created_at`, `sha256` |
| `test_cli_save_duplicate_returns_1` | `save` twice with the same name | Second returns `1`; stderr contains `--overwrite`; **no traceback in the output** |
| `test_cli_save_overwrite_returns_0` | `main(["save", "a", "--overwrite"])` after a first save | Returns `0` |
| `test_cli_restore_refuses_without_marker` | Save, `disable`, `main(["restore", "a"])` | Returns `1`; stderr names `.testing-instance` and `--force` |
| `test_cli_restore_prints_the_undo_name` | `enable`, save, restore | Returns `0`; stdout contains a `_pre-restore-` name that exists on disk |
| `test_cli_restore_refuses_when_database_is_locked` | Hold a `BEGIN EXCLUSIVE` on the DB from a second `sqlite3` connection, then `main(["restore", "a"])` | Returns `1`; stderr mentions `just demo-stop`; the checkpoint is unchanged |
| `test_cli_restore_force_bypasses_the_lock_probe` | Same lock held, `main(["restore", "a", "--force"])` | The probe does not block it (the restore may still fail on the file rename on Windows — assert only that the refusal message is absent) |
| `test_cli_restore_probe_releases_its_connection` | Restore normally, then open and `BEGIN EXCLUSIVE` a fresh connection | Succeeds — proving the probe closed its own handle |
| `test_cli_delete_returns_0_and_hides_it` | Save then `main(["delete", "a"])` | Returns `0`; `main(["list"])` output no longer contains `a` |
| `test_cli_unknown_name_returns_1` | `main(["restore", "nope"])` | Returns `1`, no traceback |
| `test_cli_invalid_name_returns_1` | `main(["save", "Bad Name"])` | Returns `1`; stderr states the naming rule |
| `test_cli_enable_disable_toggle_marker` | `main(["enable"])`, `main(["disable"])` | Marker file created then removed; both return `0` |
| `test_cli_show_matches_list_json` | Save, `main(["show", "a"])` vs `main(["list", "--json"])` | The `show` object equals the single element of the list |
| `test_restic_excludes_checkpoints` | Read `ops/backup/restic-backup.sh` | Contains `--exclude '/data/checkpoints'` |
| `test_justfile_exposes_ckpt_recipes` | Read `justfile` | Defines `ckpt-enable`, `ckpt-save`, `ckpt-restore`, `ckpt-list`, `ckpt-delete`, `ckpt-show` |

Shared fixture path: `backend/tests/conftest.py` (lift `instance` here from
`test_checkpoint_store.py` in this phase's first test step, and update that module's import).

## Verification

```
cd backend && uv run pytest tests/test_checkpoint_cli.py tests/test_checkpoint_store.py tests/test_checkpoint_meta.py -x -q
cd backend && uv run pytest -x -q -n auto
cd backend && uv run ruff check src tests alembic && uv run ruff format --check src tests alembic
cd backend && uv run python -m evertold.checkpoint --help
```

Manual smoke — the real workflow, end to end:

```
just demo
# in the browser: add a Viewer and a life fact
just demo-stop
just ckpt-enable
just ckpt-save alpha-1 --note "manual smoke"
just ckpt-list
# start the demo again, delete the Viewer through the app, stop it
just ckpt-restore alpha-1
just demo
```

The Viewer is back and the browser is still signed in without re-claiming. Then verify the undo
path: `just ckpt-list --all` shows a `_pre-restore-*` entry, and restoring it returns the deleted
state. Hand off to the qa-boundary-tester agent per the user-global workflow.
