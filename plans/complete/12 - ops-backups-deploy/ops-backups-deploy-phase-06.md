# Plan: Ops, backups & NAS deployment — Phase 6: Migration safety gate & update runbook

## Phase Context

Phase 6 of 7. Phase 1 established the production stack; phase 4 established the backup
engines. (This phase does not depend on 2, 3 or 5.)
This phase puts a gate between a `docker compose up --build` and the family's memories:
before any migration runs, take a verified online backup of the SQLite file and check the
database's integrity, and **refuse to migrate at all** if either fails. Plus the one-page,
boring update runbook.
Run this after `ops-backups-deploy-phase-01.md` is complete.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

Stack decisions live in `plans/ops-backups-deploy/strategy-ops-backups-deploy.md`.

## Context

`scripts/entrypoint.sh` today runs `uv run --no-sync alembic upgrade head` and then starts
uvicorn. Its own comment says phase 12 adds the pre-migration backup. Until it does, a bad
migration on the NAS is unrecoverable in place — and `scripts/nas-update.sh` runs unattended
from cron, so nobody is watching when it happens. CLAUDE.md is explicit: *"Migrations must be
reversible or back up the SQLite file before running."*

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| The line to replace | `scripts/entrypoint.sh` |
| Programmatic alembic wrapper | `backend/src/evertold/migrations.py` — `alembic_config()`, `upgrade_to_head()` |
| Database path and data dir | `backend/src/evertold/config.py` — `data_dir`, `database_url` (L143) |
| Pragma contract a restored/backed-up file must satisfy | `backend/src/evertold/db.py` — `_set_sqlite_pragmas` |
| Atomic write-then-replace pattern | `backend/src/evertold/instance.py` — `get_instance_id()` |
| Existing migration test conventions | `backend/tests/test_migrations.py`, `backend/tests/conftest.py` — `run_migrations()` |
| Package created in phase 5 (or create it here if 5 has not run) | `backend/src/evertold/ops/__init__.py` |
| What restic already excludes | `ops/backup/restic-backup.sh` — `--exclude '/data/pre-migration'` |

## Approach

A new `evertold.ops.prebackup` module using **`sqlite3.Connection.backup()`**, the stdlib
online-backup API. A filesystem copy of a WAL-mode database is not a valid backup — the WAL
holds committed pages the main file does not — and `VACUUM INTO` rebuilds rather than copies,
so it would mask corruption rather than preserve evidence of it. `Connection.backup()` is
WAL-safe, needs no external `sqlite3` binary in the image, and is stdlib.

The gate then verifies the **copy**, not the original: `PRAGMA integrity_check` plus
`PRAGMA foreign_key_check` on the file that was just written. Verifying the source would
prove nothing about whether the backup is restorable, which is the only property that
matters here.

`evertold.ops.migrate` is the new entrypoint step: check → back up → verify the copy →
prune old copies → `upgrade_to_head()`. Any failure exits non-zero, and the entrypoint's
`set -e` then stops the container from starting. A container that refuses to boot is a
loud, recoverable failure; a container that boots on a half-migrated database is not.

Considered and rejected: backing up *after* a successful integrity check of the source only.
An already-corrupt database still deserves a preserved copy — that copy is the forensic
artifact, and refusing to make one because the source is bad is exactly backwards.

## Implementation Steps

### Step 1 — Settings for the gate
**Model:** haiku — two bounded fields in the established style.

Modify `backend/src/evertold/config.py`, in the backups block:

```python
    # Where pre-migration copies land. Inside the data volume so a `docker compose down -v`
    # cannot take them, and excluded from restic (ops/backup/restic-backup.sh) because the
    # nightly snapshot already contains the migrated database.
    pre_migration_dirname: str = "pre-migration"
    # How many pre-migration copies to keep. Each is a full copy of the database, so this is
    # a disk-space bound, not a retention policy — restic owns real history.
    pre_migration_keep: int = Field(default=10, ge=1, le=100)
```

### Step 2 — Online backup and integrity gates
**Model:** opus — `Connection.backup()` vs a file copy, and verifying the copy rather than the source, are the two things that make this module worth anything.

Create `backend/src/evertold/ops/prebackup.py`:

```python
"""Taking a verified copy of the SQLite database before anything is allowed to change it.

Three things here are deliberate and easy to get wrong:

1. `sqlite3.Connection.backup()`, not `shutil.copy`. The database runs in WAL mode
   (`db.py::_set_sqlite_pragmas`), so committed pages live in `-wal` until a checkpoint —
   copying the main file alone produces a backup that is missing recent memories and looks
   perfectly valid. Not `VACUUM INTO` either: that rebuilds the database from its content,
   which would launder exactly the corruption this copy exists to preserve evidence of.

2. The integrity checks run against the COPY, not the source. The only property that matters
   is whether the copy is restorable; checking the original proves nothing about that.

3. A failed check does not delete the copy. If the source is already damaged, that copy is
   the forensic artifact — refusing to keep it because it is imperfect is backwards.
"""

import logging
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

logger = logging.getLogger(__name__)


class PreBackupError(RuntimeError):
    """Raised when a verified pre-migration copy could not be produced. Callers must treat
    this as 'do not migrate' — never as a warning to log and continue past."""


def integrity_check(db_path: Path) -> tuple[bool, str]:
    """Run `PRAGMA integrity_check` and `PRAGMA foreign_key_check`. Returns (ok, detail).

    Both, not just the first: `integrity_check` validates the b-tree structure and says
    nothing about a dangling foreign key, which is the shape a half-applied migration leaves
    behind. `integrity_check` returns the single row 'ok' when healthy; `foreign_key_check`
    returns zero rows when healthy.
    """
    connection = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        rows = connection.execute("PRAGMA integrity_check").fetchall()
        if rows != [("ok",)]:
            return False, f"integrity_check: {rows!r}"
        violations = connection.execute("PRAGMA foreign_key_check").fetchall()
        if violations:
            return False, f"foreign_key_check found {len(violations)} violation(s)"
        return True, "ok"
    except sqlite3.DatabaseError as exc:
        # A file too damaged to even open reports here rather than as a bad pragma result.
        return False, f"could not open the database: {exc}"
    finally:
        connection.close()


def backup_filename(revision: str | None, *, now: datetime | None = None) -> str:
    """`<utc-timestamp>-<revision>.db`. Timestamp first so a lexical sort is a chronological
    sort, which is what makes pruning a simple `sorted()[:-keep]`."""
    moment = now if now is not None else datetime.now(UTC)
    stamp = moment.strftime("%Y%m%dT%H%M%SZ")
    return f"{stamp}-{revision or 'unknown'}.db"


def make_backup(db_path: Path, dest_dir: Path, *, revision: str | None = None) -> Path:
    """Take a verified online backup. Raises `PreBackupError` if it cannot be verified.

    Returns the path to the copy. The copy is left in place even when verification fails —
    see the module docstring.
    """
    dest_dir.mkdir(parents=True, exist_ok=True)
    destination = dest_dir / backup_filename(revision)

    source = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    target = sqlite3.connect(destination)
    try:
        source.backup(target)
    except sqlite3.Error as exc:
        raise PreBackupError(f"could not copy the database: {exc}") from exc
    finally:
        target.close()
        source.close()

    ok, detail = integrity_check(destination)
    if not ok:
        raise PreBackupError(f"the pre-migration copy failed its own integrity check: {detail}")

    size = destination.stat().st_size
    if size == 0:
        raise PreBackupError("the pre-migration copy is empty")
    logger.info("Pre-migration backup written to %s (%d bytes)", destination, size)
    return destination


def prune(dest_dir: Path, keep: int) -> list[Path]:
    """Delete all but the newest `keep` copies. Returns what was deleted.

    Never raises on a delete failure: failing to free disk space must not be the reason a
    migration is refused. Logs and moves on.
    """
    if not dest_dir.is_dir():
        return []
    existing = sorted(p for p in dest_dir.glob("*.db") if p.is_file())
    doomed = existing[: max(len(existing) - keep, 0)]
    removed = []
    for path in doomed:
        try:
            path.unlink()
            removed.append(path)
        except OSError:
            logger.warning("Could not prune old pre-migration backup %s", path, exc_info=True)
    if removed:
        logger.info("Pruned %d old pre-migration backup(s)", len(removed))
    return removed
```

### Step 3 — The gated migration entry point
**Model:** opus — the fresh-install branch and the exit codes are what stand between an unattended cron update and a lost family.

Create `backend/src/evertold/ops/migrate.py`:

```python
"""`python -m evertold.ops.migrate` — the only supported way to migrate this app.

Replaces the bare `alembic upgrade head` the entrypoint used to run. The order is:

    integrity check (source) -> verified online backup -> prune -> upgrade head

and ANY failure before the upgrade exits non-zero without migrating. `scripts/entrypoint.sh`
runs under `set -e`, so a non-zero exit here stops the container from starting at all. That
is the intended outcome: a container that refuses to boot is loud and recoverable; one that
boots on a half-migrated database is neither.

The source integrity check is reported but is NOT by itself a refusal — an already-damaged
database still needs its copy taken, and refusing before making one would destroy the
evidence. The refusal comes from the copy failing verification.
"""

import logging
import sqlite3
import sys
from pathlib import Path

from evertold.config import get_settings
from evertold.logging_config import configure_logging
from evertold.migrations import upgrade_to_head
from evertold.ops.prebackup import PreBackupError, integrity_check, make_backup, prune

logger = logging.getLogger(__name__)


def _current_revision(db_path: Path) -> str | None:
    try:
        connection = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    except sqlite3.Error:
        return None
    try:
        row = connection.execute("SELECT version_num FROM alembic_version").fetchone()
        return row[0] if row else None
    except sqlite3.DatabaseError:
        # No alembic_version table: never migrated. Not an error.
        return None
    finally:
        connection.close()


def main() -> int:
    settings = get_settings()
    configure_logging(settings.data_dir)
    db_path = settings.data_dir / "evertold.db"

    if not db_path.exists():
        # A fresh install has nothing to back up and nothing to corrupt. Migrating straight
        # to head is correct here; refusing would make first boot impossible.
        logger.info("No database at %s yet; migrating a fresh install", db_path)
        upgrade_to_head()
        return 0

    ok, detail = integrity_check(db_path)
    if not ok:
        # Reported loudly, but we still take the copy below — that copy is the evidence.
        logger.error("The live database failed its integrity check: %s", detail)

    revision = _current_revision(db_path)
    dest_dir = settings.data_dir / settings.pre_migration_dirname
    try:
        backup = make_backup(db_path, dest_dir, revision=revision)
    except PreBackupError:
        logger.exception("REFUSING TO MIGRATE: no verified pre-migration backup could be made")
        return 2
    except OSError:
        logger.exception("REFUSING TO MIGRATE: the pre-migration backup could not be written")
        return 2

    if not ok:
        logger.error(
            "REFUSING TO MIGRATE: the live database is damaged. A copy is preserved at %s. "
            "Restore from a backup (docs/ops/RESTORE-DRILL.md) rather than migrating.",
            backup,
        )
        return 3

    prune(dest_dir, settings.pre_migration_keep)
    logger.info("Migrating from revision %s (backup at %s)", revision or "none", backup)
    upgrade_to_head()
    logger.info("Migration complete")
    return 0


if __name__ == "__main__":
    sys.exit(main())
```

Distinct exit codes (2 = no backup, 3 = damaged source) so the update runbook's
troubleshooting table can tell the two apart.

### Step 4 — Wire the entrypoint
**Model:** sonnet — three lines, but this is the line that actually arms the gate.

Modify `scripts/entrypoint.sh`:

```sh
#!/bin/sh
set -e

# Gated migration: takes a verified online backup of the SQLite file and refuses to migrate
# if it cannot (evertold/ops/migrate.py). `set -e` above turns that refusal into a container
# that will not start — which is the point. Do NOT replace this with `alembic upgrade head`.
uv run --no-sync python -m evertold.ops.migrate

exec uv run --no-sync uvicorn evertold.main:app --host 0.0.0.0 --port 8000
```

Verify the Dockerfile's `EVERTOLD_DATA_DIR=/data` means `data/pre-migration/` lands on the
mounted volume, not the container layer — it does, but confirm before finishing.

### Step 5 — The update runbook
**Model:** sonnet — prose, one page, deliberately boring.

Create `docs/ops/UPDATE.md`. One page. Numbered. No cleverness.

1. **Before you start** — open `/admin/backups` and confirm both targets are green. If the
   off-site target is stale, fix that first; an update is the worst time to be relying on a
   backup you have not got.
2. **Pull** — `cd /volume1/docker/evertold/repo && git pull --ff-only`.
3. **Update** — `just prod-rebuild` (or let `scripts/nas-update.sh` do it on its schedule).
   Note that migrations run automatically inside the container and are gated.
4. **Watch it come up** — `just prod-logs`. Expect `Pre-migration backup written to …`, then
   `Migration complete`, then uvicorn's startup line.
5. **Verify health** — `curl -fsS https://<hostname>/api/health` shows `"journal_mode":"wal"`
   and a `schema_revision` matching `cd backend && uv run alembic heads`.
6. **Verify the app** — sign in as Steward, open one journal, open one entry, run one search.
   Sixty seconds, and it catches what a health check cannot.
7. **If the container will not start** — the troubleshooting table:
   | Symptom | Exit code in the log | What it means | What to do |
   |---|---|---|---|
   | `REFUSING TO MIGRATE: no verified pre-migration backup` | 2 | Disk full, or `data/pre-migration` is not writable | Free space or fix permissions, then restart. **Do not** bypass the gate. |
   | `REFUSING TO MIGRATE: the live database is damaged` | 3 | `integrity_check`/`foreign_key_check` failed on the live file | Stop. Restore per `docs/ops/RESTORE-DRILL.md`. A copy is preserved in `data/pre-migration/`. |
   | Alembic error after the backup line | 1 | The migration itself failed | The pre-migration copy is intact; restore it over `data/evertold.db` with the app stopped, then report the migration bug. |
8. **Rolling back** — `git checkout <previous-tag> && just prod-rebuild`, and if the schema
   moved, stop the app and copy the matching file out of `data/pre-migration/` back to
   `data/evertold.db` (with its `-wal`/`-shm` siblings removed). State plainly that
   downgrade migrations are not exercised and the backup file is the supported path.
9. **Bumping the pinned images** — `cloudflared` and `litestream` are pinned in
   `docker-compose.prod.yml` on purpose. Bump one at a time, and re-run
   `scripts/restore-drill.sh` after a litestream bump specifically, since its on-disk format
   is what the drill depends on.

## Tests

New file `backend/tests/test_ops_migrate.py`. Reuse `backend/tests/conftest.py`'s
`EVERTOLD_DATA_DIR` + `get_settings.cache_clear()` pattern and its `run_migrations()` helper.

| Test name | Setup | Expected result |
|---|---|---|
| `test_fresh_install_migrates_without_a_backup` | Empty data dir, no `evertold.db` | `main()` returns 0; the database exists and is at head; `data/pre-migration/` is empty or absent |
| `test_backup_is_written_before_migrating` | Migrated DB with one entry; add a new head revision (or monkeypatch `upgrade_to_head` to assert ordering) | `main()` returns 0; exactly one file in `data/pre-migration/`; it opens and its `integrity_check` passes |
| `test_backup_captures_unwal_checkpointed_writes` | Write rows, do **not** checkpoint, then back up | The copy contains those rows — the test that fails if someone swaps in `shutil.copy` |
| `test_migration_refused_when_backup_dir_is_unwritable` | `pre_migration_dirname` pointing at a path that cannot be created (patch `mkdir` to raise `OSError`) | Returns 2; `alembic_version` is **unchanged** — assert the revision before and after |
| `test_migration_refused_when_the_copy_fails_verification` | Monkeypatch `integrity_check` to fail for the destination path only | Returns 2; no migration ran; the copy is still on disk |
| `test_migration_refused_on_a_damaged_source` | Truncate/corrupt the middle of a migrated `evertold.db` | Returns 3; a copy exists in `data/pre-migration/`; the log names it |
| `test_upgrade_is_not_called_when_the_gate_fails` | Monkeypatch `upgrade_to_head` to raise if called; force a gate failure | It is never called |
| `test_prune_keeps_the_newest_n` | 15 dated `.db` files, `pre_migration_keep=10` | 10 remain and they are the 10 newest by name |
| `test_prune_survives_an_undeletable_file` | Patch `Path.unlink` to raise `OSError` for one file | Returns without raising; the others are still attempted |
| `test_prune_on_a_missing_directory` | No `pre-migration` dir | Returns `[]`, does not create it, does not raise |
| `test_integrity_check_detects_a_foreign_key_violation` | Insert an orphan row with `PRAGMA foreign_keys=OFF` | `integrity_check()` returns `(False, ...)` mentioning `foreign_key_check` |
| `test_integrity_check_on_a_non_database_file` | A text file named `.db` | `(False, ...)`, no unhandled exception |
| `test_backup_filename_sorts_chronologically` | Three filenames from increasing timestamps | `sorted()` order equals chronological order — the assumption `prune` rests on |
| `test_current_revision_is_none_before_first_migration` | Fresh SQLite file with no `alembic_version` | Returns `None`, does not raise |

## Verification

```bash
cd backend && uv run pytest tests/test_ops_migrate.py -x -q
cd backend && uv run pytest -x -q -n auto
cd backend && uv run ruff check src tests && uv run ruff format --check src tests

# The gate on a real database
cd backend && EVERTOLD_DATA_DIR=../data uv run python -m evertold.ops.migrate
ls -la data/pre-migration/          # one new timestamped .db
cd backend && uv run python -c "import sqlite3,sys; p=sys.argv[1]; \
    print(sqlite3.connect(p).execute('PRAGMA integrity_check').fetchone())" \
    ../data/pre-migration/*.db      # ('ok',)

# The gate REFUSING, which is the behaviour that matters
cd backend && EVERTOLD_DATA_DIR=../data EVERTOLD_PRE_MIGRATION_DIRNAME=/dev/null/nope \
    uv run python -m evertold.ops.migrate; echo "exit=$?"   # exit=2, and no migration ran

# In the container
just prod-rebuild && just prod-logs   # expect "Pre-migration backup written to …" then
                                      # "Migration complete" before uvicorn starts
```
