# Plan: NAS Testing Loop & State Checkpoints — Phase 3: Checkpoint core

## Phase Context

Phase 3 of 5. Phases 1–2 built the deploy loop and are independent of this one; nothing about
checkpoints exists yet. This phase builds the whole backend module: metadata, verified snapshot
save, guarded and reversible restore, list, and delete — plus the promotion of
`ops/migrate.py::_current_revision` into `ops/prebackup.py` so there is one revision reader.
No CLI, no `just` recipes, no NAS transport — phases 4 and 5 add each.

Strategy index: `plans/nas-testing-checkpoints/strategy-nas-testing-checkpoints.md`.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| WAL-safe verified copy, and the three principles that must not be broken | `backend/src/evertold/ops/prebackup.py:1-24` (module docstring), `make_backup()` at `:69` |
| `integrity_check(db_path) -> tuple[bool, str]` — both pragmas, run on the **copy** | `backend/src/evertold/ops/prebackup.py:31` |
| Reading `alembic_version` from an arbitrary file, tolerating a never-migrated DB | `backend/src/evertold/ops/migrate.py:30` (`_current_revision`) |
| Marker-guard + refuse-unless-`--force` + rename-never-delete | `backend/src/evertold/demo_seed/reset.py` (`RefusedToResetError`, `reset_database`) |
| `db.reset_engine()` before touching the database file; deleting `-wal`/`-shm` siblings | `backend/src/evertold/demo_seed/reset.py:44-55` |
| `upgrade_to_head()` | `backend/src/evertold/migrations.py:18` |
| `alembic_config()` — needed to enumerate known revisions | `backend/src/evertold/migrations.py:10` |
| Aware-UTC now (**never** `datetime.utcnow()`) | `backend/src/evertold/models/base.py:18` (`utcnow`) |
| `Settings` shape, `env_prefix="EVERTOLD_"`, `get_settings()` / `.cache_clear()` | `backend/src/evertold/config.py:11-14` |
| Table names to count | `person`, `journal`, `entry`, `prompt`, `life_fact`, `audience`, `grant`, `reaction`, `device_session` (see `models/*.py` `__tablename__`) |
| Test fixture conventions (`tmp_path`, `monkeypatch`, `run_migrations`, `db_session`) | `backend/tests/conftest.py` |

## Approach

A checkpoint is a directory `<data_dir>/checkpoints/<name>/` holding `db.sqlite` (a verified
`sqlite3.Connection.backup()` copy) and `meta.json`. `ops/prebackup.py` already encodes exactly
the right instincts for producing such a copy — `.backup()` rather than `shutil.copy` because WAL
pages would be missed, `VACUUM INTO` rejected because it launders corruption, the integrity check
run against the copy rather than the source, and a failed copy preserved as evidence — so this
module imports `integrity_check` and follows `make_backup`'s body rather than inventing a second
snapshot path.

Restore is the dangerous half and gets two independent guards. The first is an opt-in marker,
`<data_dir>/.testing-instance`, written only by an explicit `enable_testing_instance()` call (and
by `demo_seed`, whose database is disposable by definition); without it, restore refuses. The
second is unconditional: before overwriting anything, restore takes its own auto-checkpoint of
the current database under a reserved `_pre-restore-<ts>` name that the public name regex cannot
produce. That holds even under `--force`, so no invocation of this module can make state
unrecoverable — which is what "memories are sacred" demands of a tool whose entire job is to
overwrite a database.

Schema drift is handled asymmetrically on purpose. Restoring an *older* checkpoint runs
`upgrade_to_head()` afterwards, which is the same forward path `ops/migrate.py` already exercises
on every boot. Restoring a checkpoint whose revision the current code has never heard of is a
hard refusal, because the only way to serve it would be a downgrade, and `docs/ops/UPDATE.md` §8
states plainly that downgrade migrations are not a supported path in this project.

Counts for `meta.json` are read from the **snapshot** with a read-only `sqlite3` connection, not
from the live ORM session. The metadata must describe the file it ships with, and a raw
`SELECT count(*)` per table needs no engine juggling and works on a file that is not the
configured database. It is a different query set from `demo_seed/__main__.py::_collect_counts`
(which reports fixture-shape counts for a seed report), not a duplicate of it.

## Implementation Steps

### Step 1 — Promote `current_revision` into `ops/prebackup.py`

**Model:** opus — a cross-module move touching the migration gate, whose failure mode (a wrong revision read on the boot path) is silent.

In `backend/src/evertold/ops/prebackup.py`, add a public `current_revision(db_path: Path) -> str | None`
with the body of `ops/migrate.py::_current_revision` moved verbatim — including its comment that
a missing `alembic_version` table means "never migrated. Not an error." Place it after
`integrity_check` and before `backup_filename`. It needs the `sqlite3` import already present.

In `backend/src/evertold/ops/migrate.py`, delete `_current_revision` and add `current_revision` to
the existing `from evertold.ops.prebackup import ...` line, updating its two call sites. Do not
change any behaviour — `backend/tests/test_ops_migrate.py` must still pass untouched. If that test
imports `_current_revision` by name, update the import there rather than keeping a private alias.

### Step 2 — `Settings.checkpoint_dir` and the resolved root

**Model:** sonnet — a small, well-specified config addition with a test backstop.

In `backend/src/evertold/config.py`, add after `data_dir` / `static_dir`:

```python
    # Where named test-state checkpoints live. Defaults to a `checkpoints/` directory inside
    # data_dir, which puts it on the same volume as the database it snapshots (so the final
    # rename is atomic), inside the NAS bind mount (so scp can reach it without entering the
    # container), and already inside .gitignore's `data/`.
    checkpoint_dir: Path | None = None
```

And a property beside the existing `dev_mailbox_dir` property:

```python
    @property
    def checkpoint_root(self) -> Path:
        return self.checkpoint_dir if self.checkpoint_dir is not None else self.data_dir / "checkpoints"
```

Add a `field_validator("checkpoint_dir", mode="before")` that treats `""` as unset, mirroring the
existing `static_dir` validator at `config.py:162` verbatim in shape — an empty
`EVERTOLD_CHECKPOINT_DIR=` in a `.env` must not become `Path(".")`.

### Step 3 — `backend/src/evertold/checkpoint/meta.py`

**Model:** sonnet — a new file, fully specified below, with the datetime handling called out and covered by named tests.

```python
"""What a checkpoint says about itself.

The metadata describes the snapshot it ships beside, not the live database — every field is
read from `db.sqlite` after the copy is taken, so a checkpoint that is later moved to another
machine still reports what is actually in it.
"""
```

Constants: `META_FILENAME = "meta.json"`, `DB_FILENAME = "db.sqlite"`, `FORMAT_VERSION = 1`.

```python
@dataclass(frozen=True)
class CheckpointMeta:
    name: str
    created_at: datetime          # aware UTC
    schema_revision: str | None   # None = the snapshot was never migrated
    sha256: str                   # of db.sqlite
    db_bytes: int
    counts: dict[str, int]
    note: str | None = None
    source_host: str | None = None
    git_commit: str | None = None
    format_version: int = FORMAT_VERSION
```

Functions:

- `sha256_file(path: Path) -> str` — stream in 1 MiB chunks; a snapshot can be tens of MB and
  `read_bytes()` on the whole file is needless.
- `to_json(meta) -> str` — `json.dumps(..., indent=2, sort_keys=True)` + a trailing newline;
  `created_at` serialized with `.isoformat()`.
- `write_meta(directory: Path, meta: CheckpointMeta) -> Path` — writes `directory / META_FILENAME`.
- `read_meta(directory: Path) -> CheckpointMeta` — parses, and:
  - raises `CheckpointCorruptError` (imported from `store.py`? **no** — define the exception
    hierarchy here in `meta.py` and import it into `store.py`, so `meta.py` has no upward
    dependency) on malformed JSON, a missing required key, or a `format_version` greater than
    `FORMAT_VERSION`;
  - parses `created_at` with `datetime.fromisoformat` and, **if the result is naive, attaches
    `UTC` explicitly** — never leave a naive datetime in the dataclass. Assert-and-normalize at
    this one boundary so nothing downstream has to wonder.
- `count_rows(db_path: Path) -> dict[str, int]` — opens `f"file:{db_path}?mode=ro"` with
  `uri=True`, and for each name in
  `("person", "journal", "entry", "prompt", "life_fact", "audience", "grant", "reaction", "device_session")`
  runs `SELECT count(*) FROM "<table>"`. A `sqlite3.DatabaseError` for one table (the table does
  not exist in an older snapshot) records `-1` for that key rather than failing the whole save —
  metadata is descriptive, and a snapshot must never be unsavable because a table was added last
  month. Quote the identifier: `grant` is a SQL keyword and an unquoted `FROM grant` is a syntax
  error.

Exceptions defined here:

```python
class CheckpointError(RuntimeError): ...
class CheckpointCorruptError(CheckpointError): ...
```

### Step 4 — `backend/src/evertold/checkpoint/store.py`, part 1: paths, listing, save

**Model:** opus — the save path decides what a checkpoint means and must preserve prebackup's failed-copy-is-evidence rule; the staging/rename dance is where an interrupted save silently produces a half-checkpoint.

Additional exceptions (subclassing `CheckpointError` from `meta.py`):
`CheckpointNotFoundError`, `CheckpointExistsError`, `RefusedToRestoreError`, `InvalidCheckpointNameError`.

Constants:

```python
#: Public names. The leading character rules `_` out by construction, which is what reserves
#: the `_pre-restore-*` and `_replaced-*` namespaces for this module's own bookkeeping.
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
AUTO_RESTORE_PREFIX = "_pre-restore-"
REPLACED_PREFIX = "_replaced-"
TESTING_MARKER_FILENAME = ".testing-instance"
AUTO_KEEP = 5
```

Functions:

- `validate_name(name: str) -> str` — returns the name or raises `InvalidCheckpointNameError`
  with a message naming the rule ("lowercase letters, digits, `.`, `-` and `_`, starting with a
  letter or digit, 64 characters max"). Reject `.` and `..` explicitly even though the regex
  already does — the error message matters more than the redundancy.
- `checkpoint_root() -> Path` — `get_settings().checkpoint_root`, `mkdir(parents=True, exist_ok=True)`.
- `checkpoint_path(name: str) -> Path` — `checkpoint_root() / validate_name(name)`.
- `testing_marker_path() -> Path` — `get_settings().data_dir / TESTING_MARKER_FILENAME`.
- `is_testing_instance() -> bool`, `enable_testing_instance() -> Path` (writes the marker with a
  one-line body naming the module that wrote it, mirroring `reset.py`'s `.demo-seed` marker),
  `disable_testing_instance() -> None` (`unlink(missing_ok=True)`).
- `list_checkpoints(*, include_internal: bool = False) -> list[CheckpointMeta]` — iterates
  `checkpoint_root()` directories, skipping names starting with `_` or `.` unless
  `include_internal`; reads each `meta.json`, and **skips with a `logger.warning` rather than
  raising** when one is unreadable — one corrupt checkpoint must not make `list` unusable. Sorted
  by `created_at` descending.
- `save(name: str, *, note: str | None = None, overwrite: bool = False) -> CheckpointMeta`:

  1. `validate_name(name)`; `db_path = get_settings().data_dir / "evertold.db"`; raise
     `CheckpointError` if it does not exist.
  2. `dest = checkpoint_path(name)`; if `dest.exists()` and not `overwrite`, raise
     `CheckpointExistsError` naming the `--overwrite` flag.
  3. Staging: `staging = checkpoint_root() / f".staging-{uuid4().hex}"`, `mkdir()`. Everything is
     built here and moved into place last, so an interrupted save leaves a `.staging-*` directory
     (skipped by `list_checkpoints`) and never a half-written checkpoint under a real name.
  4. Snapshot, following `prebackup.make_backup`'s body:
     ```python
     source = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
     target = sqlite3.connect(staging / meta.DB_FILENAME)
     try:
         source.backup(target)
     finally:
         target.close(); source.close()
     ```
     Keep prebackup's reasoning in a comment here: `.backup()` and not `shutil.copy`, because WAL
     pages that have not been checkpointed live in `-wal` and a plain file copy silently omits
     recent entries.
  5. `ok, detail = integrity_check(staging / DB_FILENAME)`. On failure: rename the staging
     directory to `checkpoint_root() / f"{name}.failed-{ts}"`, log an error, and raise
     `CheckpointError` naming that path. **Do not delete it** — prebackup's third principle: if
     the source is already damaged, the copy is the forensic artifact.
  6. Build the meta: `sha256_file`, `stat().st_size`, `count_rows`,
     `current_revision(staging / DB_FILENAME)`, `utcnow()`, `socket.gethostname()` for
     `source_host`, and `git_commit` from
     `subprocess.run(["git", "rev-parse", "HEAD"], cwd=..., capture_output=True, text=True, timeout=5)`
     — wrapped so that a missing `git`, a non-zero exit, or a `TimeoutExpired` yields `None`
     rather than failing the save. In the container there is no git checkout, and that is normal.
  7. `write_meta(staging, meta)`.
  8. If `dest.exists()`: `dest.replace(checkpoint_root() / f"{REPLACED_PREFIX}{name}-{ts}")` —
     an overwrite renames the old checkpoint aside rather than deleting it, and the replaced
     copies are pruned by `prune_internal()`.
  9. `staging.replace(dest)`.
  10. `prune_internal()`; log `"Saved checkpoint %s (%d bytes, revision %s)"`; return the meta.

- `prune_internal(keep: int = AUTO_KEEP) -> list[Path]` — for each of the two internal prefixes
  independently, keep the `keep` newest by directory name (the timestamps are lexicographically
  sortable) and `shutil.rmtree` the rest. Note in a comment that `prebackup.prune()` is not
  reusable here: it prunes *files* by `mtime`, and these are directories keyed by a name-embedded
  timestamp.

Timestamp helper: `_stamp() -> str` returning `utcnow().strftime("%Y%m%d-%H%M%S")` — used by every
internal name so they sort lexicographically.

### Step 5 — `store.py`, part 2: restore and delete

**Model:** opus — this is the destructive path; the guard ordering, the always-on auto-checkpoint, and the WAL-sibling handling each fail silently if wrong.

`restore(name: str, *, force: bool = False, migrate: bool = True) -> CheckpointMeta`:

1. `path = checkpoint_path(name)`; raise `CheckpointNotFoundError` if `path` or its `meta.json`
   is missing, listing the available names in the message.
2. `meta = read_meta(path)`; `snapshot = path / DB_FILENAME`; raise `CheckpointCorruptError` if
   absent.
3. **Verify before trusting**, in this order — cheapest and most specific first:
   - `sha256_file(snapshot) != meta.sha256` → `CheckpointCorruptError` ("the snapshot does not
     match its recorded digest; it was modified or the transfer truncated it").
   - `integrity_check(snapshot)` → `CheckpointCorruptError` with the pragma detail.
4. **Schema guard.** Collect every revision the current code knows with
   `ScriptDirectory.from_config(alembic_config()).walk_revisions()` (import
   `from alembic.script import ScriptDirectory`), building `{rev.revision for rev in ...}`. If
   `meta.schema_revision` is not `None` and not in that set, raise `RefusedToRestoreError`:
   the checkpoint was taken by newer code, and serving it would need a downgrade, which this
   project does not support (`docs/ops/UPDATE.md` §8). `--force` does **not** bypass this one —
   say so in the message. A `schema_revision` of `None` (never-migrated snapshot) is allowed;
   `upgrade_to_head()` will bring it up.
5. **Marker guard.** If not `is_testing_instance()` and not `force`, raise
   `RefusedToRestoreError` with the `demo_seed/reset.py`-shaped message: this database has no
   `.testing-instance` marker and does not look like a testing instance; run
   `checkpoint enable` if it is one, or pass `--force` if you really mean it.
6. **Always take an auto-checkpoint of the current state**, before anything is overwritten and
   regardless of `force`. Snapshot `data/evertold.db` (when it exists) into
   `checkpoint_root() / f"{AUTO_RESTORE_PREFIX}{_stamp()}"` using the same staging-and-rename
   body as `save`, with `note=f"auto-saved before restoring {name}"`. Factor that body into a
   private `_snapshot_into(dest_name, *, note) -> CheckpointMeta` used by both `save` and here,
   rather than writing it twice. If the auto-checkpoint itself fails, **abort the restore** and
   re-raise: a restore that cannot be undone is not one this module performs.
7. `db.reset_engine()` — the engine must not be holding the file open across the swap.
8. Remove the live `-wal` and `-shm` siblings *before* the swap as well as after. A stale `-wal`
   left beside a freshly-swapped `db.sqlite` is a WAL from a different database; SQLite may try to
   recover it into the new file. `reset.py` deletes them after its rename because it leaves no
   file behind; here a new file lands, so both sides matter.
9. Copy `snapshot` to `data_dir / "evertold.db.restoring"` (`shutil.copy2` is correct here — the
   snapshot is a quiesced file, not a live WAL database), then `.replace(db_path)`. Same-directory
   rename, so it is atomic.
10. Remove `-wal`/`-shm` again.
11. Write the `.testing-instance` marker: a database that was just restored from a checkpoint is a
    testing instance by definition, so a subsequent restore does not need `--force`.
12. If `migrate`: `upgrade_to_head()`. Log the revision before and after when they differ.
13. Log `"Restored checkpoint %s (saved %s); previous state auto-saved as %s"` and return `meta`.

`delete(name: str) -> Path` — `validate_name`, raise `CheckpointNotFoundError` if absent, then
**rename** to `checkpoint_root() / f"{REPLACED_PREFIX}{name}-{_stamp()}"` rather than
`rmtree`, and return that path. Pruning reclaims the space later. Deleting a fixture someone spent
an afternoon building through the UI, instantly and irreversibly, is exactly the failure this
project's invariants exist to prevent.

### Step 6 — `backend/src/evertold/checkpoint/__init__.py`

**Model:** haiku — a re-export surface with content fully specified.

Module docstring (3–4 lines: what a checkpoint is, that it is a whole-instance snapshot including
sessions, and that it is a testing tool and not a backup — `docs/ops/BACKUPS.md` owns backups).
Then re-export, with an explicit `__all__`:

`CheckpointError`, `CheckpointCorruptError`, `CheckpointExistsError`, `CheckpointNotFoundError`,
`InvalidCheckpointNameError`, `RefusedToRestoreError`, `CheckpointMeta`, `save`, `restore`,
`delete`, `list_checkpoints`, `checkpoint_root`, `checkpoint_path`, `is_testing_instance`,
`enable_testing_instance`, `disable_testing_instance`.

### Step 7 — Write the tests

**Model:** haiku — bulk test generation directly from the Tests table below, against an API that Steps 3–6 fully specify.

Two files, `backend/tests/test_checkpoint_meta.py` and `backend/tests/test_checkpoint_store.py`.

Shared local fixture (put it in `test_checkpoint_store.py`, not `conftest.py` — nothing else needs
it), following the `db_session` fixture's shape at `backend/tests/conftest.py:120`:

```python
@pytest.fixture
def instance(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """A migrated, isolated instance: EVERTOLD_DATA_DIR under tmp_path, settings cache cleared,
    engine reset both before and after so no test leaks an open handle onto tmp_path."""
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()
    db.reset_engine()
    (tmp_path / "data").mkdir(parents=True)
    upgrade_to_head()
    yield tmp_path / "data"
    db.reset_engine()
    get_settings.cache_clear()
```

`db.reset_engine()` in the teardown is load-bearing on Windows: an open SQLite handle makes
`tmp_path` cleanup fail with `PermissionError`, and the failure surfaces in whatever test runs
next rather than this one.

## Tests

| Test name | Setup | Expected result |
|---|---|---|
| `test_sha256_file_streams_large_file` | 3 MiB of random bytes in `tmp_path` | Matches `hashlib.sha256(path.read_bytes()).hexdigest()` |
| `test_meta_roundtrip_preserves_aware_utc` | Build a `CheckpointMeta` with `utcnow()`, write, read | Equal dataclass; `created_at.tzinfo is not None` and equals UTC |
| `test_read_meta_normalizes_naive_created_at` | Hand-write a `meta.json` whose `created_at` has no offset | `read_meta` returns an **aware** UTC datetime, not naive |
| `test_read_meta_rejects_future_format_version` | `meta.json` with `format_version: 99` | `CheckpointCorruptError` |
| `test_read_meta_rejects_malformed_json` | `meta.json` containing `{` | `CheckpointCorruptError`, not `json.JSONDecodeError` |
| `test_count_rows_quotes_reserved_table_names` | A migrated DB | Result contains a `"grant"` key with a non-negative count (unquoted `FROM grant` would raise) |
| `test_count_rows_missing_table_records_minus_one` | An empty SQLite file with no schema | Every key present, all `-1`; no exception |
| `test_validate_name_accepts_typical_names` | `alpha-1`, `beta.2`, `a`, `x` × 64 chars | Returned unchanged |
| `test_validate_name_rejects` (parametrized) | `""`, `"_internal"`, `"Alpha"`, `"a b"`, `"../escape"`, `"."`, `".."`, 65 chars | `InvalidCheckpointNameError` each |
| `test_save_creates_db_and_meta` | `instance` fixture, `save("alpha-1")` | `checkpoints/alpha-1/db.sqlite` and `meta.json` exist; `meta.schema_revision` equals `alembic heads` |
| `test_save_snapshot_captures_uncheckpointed_wal_writes` | Insert a `Person` and commit **without** a WAL checkpoint, then `save` | `count_rows(snapshot)["person"]` includes it — the assertion that `.backup()` was used and not `shutil.copy` |
| `test_save_refuses_existing_without_overwrite` | `save("a")` twice | Second raises `CheckpointExistsError` |
| `test_save_overwrite_renames_old_aside` | `save("a")`, mutate, `save("a", overwrite=True)` | Succeeds; exactly one `_replaced-a-*` directory exists; new `meta.created_at` is later |
| `test_save_leaves_no_staging_dir` | `save("a")` | No `.staging-*` directory remains under the root |
| `test_list_skips_internal_and_sorts_newest_first` | Three saves plus one `_pre-restore-*` | Three metas, newest first; `include_internal=True` yields four |
| `test_list_survives_a_corrupt_meta` | Two saves; truncate one `meta.json` | Returns the one good meta, does not raise |
| `test_restore_refuses_without_marker` | `save("a")`, ensure no `.testing-instance` | `RefusedToRestoreError`; the live DB is byte-identical afterwards |
| `test_restore_with_force_still_auto_checkpoints` | No marker; `restore("a", force=True)` | Succeeds; exactly one `_pre-restore-*` exists and holds the *pre-restore* row counts |
| `test_restore_round_trip_restores_rows` | `enable_testing_instance()`, insert person P1, `save("a")`, insert P2, `restore("a")` | P1 present, P2 absent; person count matches the checkpoint's meta |
| `test_restore_preserves_device_sessions` | Create a `DeviceSession`, `save`, delete it, `restore` | The session row is back — the whole reason the snapshot format was chosen |
| `test_restore_leaves_no_stale_wal_siblings` | Write until `-wal` is non-empty, then `restore` | No `evertold.db-wal` / `-shm` from the old database remains; a fresh query succeeds |
| `test_restore_writes_testing_marker` | Restore with `force=True` on an unmarked instance | `.testing-instance` exists afterwards |
| `test_restore_rejects_unknown_schema_revision` | Save, then rewrite `meta.json`'s `schema_revision` to `"deadbeef"` | `RefusedToRestoreError` naming downgrade; **also with `force=True`**; live DB untouched |
| `test_restore_rejects_tampered_snapshot` | Save, append a byte to `db.sqlite` | `CheckpointCorruptError`; live DB untouched |
| `test_restore_migrates_forward` | Save, `alembic downgrade -1` on the live DB, `restore(migrate=True)` | Live DB ends at head |
| `test_restore_missing_name_lists_available` | `restore("nope")` after `save("alpha-1")` | `CheckpointNotFoundError` whose message contains `alpha-1` |
| `test_delete_renames_rather_than_removing` | `save("a")`, `delete("a")` | `list_checkpoints()` no longer shows it; a `_replaced-a-*` directory exists holding the db |
| `test_prune_internal_keeps_newest_five` | Create 8 `_pre-restore-*` directories | 5 newest remain, 3 removed; public checkpoints untouched |
| `test_checkpoint_dir_setting_overrides_default` | `EVERTOLD_CHECKPOINT_DIR=<tmp>/elsewhere` | `checkpoint_root()` is that path |
| `test_empty_checkpoint_dir_env_is_treated_as_unset` | `EVERTOLD_CHECKPOINT_DIR=""` | `checkpoint_root()` is `data_dir / "checkpoints"`, not `Path(".")` |
| `test_current_revision_moved_to_prebackup` | Import `from evertold.ops.prebackup import current_revision`; call on a migrated DB and on a fresh empty file | Returns the head revision, and `None`, respectively |

Shared fixture path: `backend/tests/conftest.py` for `tmp_path`/`monkeypatch` conventions; the
`instance` fixture defined locally in `test_checkpoint_store.py` as specified in Step 7.

## Verification

```
cd backend && uv run pytest tests/test_checkpoint_meta.py tests/test_checkpoint_store.py tests/test_ops_migrate.py -x -q
cd backend && uv run pytest -x -q -n auto
cd backend && uv run ruff check src tests alembic && uv run ruff format --check src tests alembic
```

Manual smoke, from `backend/`:

```
uv run python -c "from evertold.checkpoint import enable_testing_instance, save, list_checkpoints; enable_testing_instance(); print(save('smoke-1', note='manual smoke')); print([m.name for m in list_checkpoints()])"
uv run python -c "from evertold.checkpoint import restore; print(restore('smoke-1'))"
```

Confirm `backend/data/checkpoints/smoke-1/{db.sqlite,meta.json}` exist and that a `_pre-restore-*`
directory appeared from the restore. Then hand the phase to the qa-boundary-tester agent per the
user-global workflow — the restore path is destructive and is exactly the shape that agent exists
for.
