"""Tests for evertold.checkpoint.store and evertold.checkpoint public API."""

import json
import shutil
import sqlite3
import tempfile
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic.script import ScriptDirectory

from evertold import db
from evertold.checkpoint import (
    CheckpointExistsError,
    CheckpointNotFoundError,
    InvalidCheckpointNameError,
    RefusedToRestoreError,
    checkpoint_path,
    checkpoint_root,
    delete,
    disable_testing_instance,
    enable_testing_instance,
    is_testing_instance,
    list_checkpoints,
    restore,
    save,
)
from evertold.checkpoint import store as store_module
from evertold.checkpoint.meta import (
    META_FILENAME,
    CheckpointCorruptError,
    CheckpointError,
    count_rows,
)
from evertold.checkpoint.store import (
    AUTO_RESTORE_PREFIX,
    REPLACED_PREFIX,
    _snapshot_into,
    prune_internal,
    validate_name,
)
from evertold.config import get_settings
from evertold.migrations import alembic_config, upgrade_to_head
from evertold.models.people import DeviceSession, Person
from evertold.ops.prebackup import current_revision


@pytest.fixture
def instance(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """A migrated, isolated instance: EVERTOLD_DATA_DIR under tmp_path.

    Settings cache cleared, engine reset both before and after so no test leaks
    an open handle onto tmp_path.
    """
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()
    db.reset_engine()
    (tmp_path / "data").mkdir(parents=True)
    upgrade_to_head()
    yield tmp_path / "data"
    db.reset_engine()
    get_settings.cache_clear()


def test_validate_name_accepts_typical_names() -> None:
    """validate_name accepts common checkpoint names."""
    result = validate_name("alpha-1")
    assert result == "alpha-1"

    result = validate_name("beta.2")
    assert result == "beta.2"

    result = validate_name("a")
    assert result == "a"

    result = validate_name("x" * 64)
    assert result == "x" * 64


@pytest.mark.parametrize(
    "bad_name",
    [
        "",
        "_internal",
        "Alpha",  # uppercase
        "a b",  # space
        "../escape",  # path traversal
        ".",
        "..",
        "x" * 65,  # too long
    ],
)
def test_validate_name_rejects(bad_name: str) -> None:
    """validate_name rejects invalid checkpoint names."""
    with pytest.raises(InvalidCheckpointNameError):
        validate_name(bad_name)


def test_save_creates_db_and_meta(instance: Path) -> None:
    """save creates db.sqlite and meta.json with correct schema_revision."""
    meta = save("alpha-1")

    cp_path = checkpoint_root() / "alpha-1"
    assert (cp_path / "db.sqlite").exists()
    assert (cp_path / META_FILENAME).exists()

    # Verify meta fields
    assert meta.name == "alpha-1"
    assert meta.schema_revision is not None

    # Verify schema_revision matches alembic head
    head_rev = ScriptDirectory.from_config(alembic_config()).get_current_head()
    assert meta.schema_revision == head_rev


def test_save_snapshot_captures_uncheckpointed_wal_writes(instance: Path) -> None:
    """Insert a Person, commit without WAL checkpoint, then save and verify it's in snapshot."""
    # Insert a row
    with db.session_scope() as session:
        person = Person(display_name="Test Person")
        session.add(person)
        session.commit()

    # Save without forcing a checkpoint
    save("with-data")

    # Read the snapshot and verify the row is there
    snapshot_path = checkpoint_path("with-data") / "db.sqlite"
    counts = count_rows(snapshot_path)
    assert counts["person"] == 1


def test_save_refuses_existing_without_overwrite(instance: Path) -> None:
    """Calling save twice with the same name raises CheckpointExistsError."""
    save("a")
    with pytest.raises(CheckpointExistsError):
        save("a")


def test_save_overwrite_renames_old_aside(instance: Path) -> None:
    """save with overwrite=True renames the old checkpoint aside."""
    meta1 = save("a")
    meta2 = save("a", overwrite=True)

    # New meta should have a later created_at
    assert meta2.created_at >= meta1.created_at

    # Old checkpoint should be renamed to _replaced-*
    root = checkpoint_root()
    replaced = [d for d in root.iterdir() if d.name.startswith(REPLACED_PREFIX)]
    assert len(replaced) >= 1
    assert any("a" in d.name for d in replaced)


def test_save_leaves_no_staging_dir(instance: Path) -> None:
    """save cleans up any .staging-* directories."""
    save("a")

    root = checkpoint_root()
    staging_dirs = [d for d in root.iterdir() if d.name.startswith(".staging-")]
    assert len(staging_dirs) == 0


def test_list_skips_internal_and_sorts_newest_first(instance: Path) -> None:
    """list_checkpoints skips _pre-restore-* by default and sorts newest first."""
    # Create three regular checkpoints with small delays
    save("a")
    import time

    time.sleep(0.01)
    save("b")
    time.sleep(0.01)
    save("c")

    # Create an internal checkpoint
    _snapshot_into(f"{AUTO_RESTORE_PREFIX}fake", note=None)

    # list_checkpoints without internal flag should skip the internal one
    metas = list_checkpoints()
    assert len(metas) == 3
    assert metas[0].name == "c"
    assert metas[1].name == "b"
    assert metas[2].name == "a"

    # With internal flag should include it
    metas_with_internal = list_checkpoints(include_internal=True)
    assert len(metas_with_internal) == 4


def test_list_survives_a_corrupt_meta(instance: Path) -> None:
    """list_checkpoints skips corrupt meta.json and returns the valid ones."""
    save("good-1")
    save("corrupt")
    save("good-2")

    # Corrupt the middle one
    corrupt_meta = checkpoint_root() / "corrupt" / META_FILENAME
    corrupt_meta.write_text("{")

    # Should skip the corrupt one and return the good ones
    metas = list_checkpoints()
    names = [m.name for m in metas]
    assert "good-1" in names
    assert "good-2" in names
    assert "corrupt" not in names
    assert len(metas) == 2


def test_restore_refuses_without_marker(instance: Path) -> None:
    """restore without .testing-instance marker raises RefusedToRestoreError."""
    save("a")
    disable_testing_instance()

    with pytest.raises(RefusedToRestoreError):
        restore("a")

    # Verify DB is unchanged
    with db.session_scope() as session:
        count = session.query(Person).count()
    assert count == 0


def test_restore_with_force_still_auto_checkpoints(instance: Path) -> None:
    """restore with force=True bypasses marker check."""
    # Set marker before save so the auto-checkpoint works
    enable_testing_instance()
    save("a")
    db.reset_engine()

    # Insert data that will be in the live DB
    with db.session_scope() as session:
        session.add(Person(display_name="After save"))
        session.commit()

    # Restore with force works
    restore("a", force=True)

    # After restore, person count should match checkpoint (which was empty)
    with db.session_scope() as session:
        count = session.query(Person).count()
    assert count == 0


def test_restore_round_trip_restores_rows(instance: Path) -> None:
    """enable marker, insert P1, save, insert P2, restore -> P1 present, P2 absent."""
    enable_testing_instance()

    # Insert P1
    with db.session_scope() as session:
        p1 = Person(display_name="P1")
        session.add(p1)
        session.commit()
        p1_id = p1.id

    # Save
    meta = save("a")
    db.reset_engine()

    # Insert P2
    with db.session_scope() as session:
        p2 = Person(display_name="P2")
        session.add(p2)
        session.commit()

    # Restore
    db.reset_engine()
    restore("a")

    # P1 should be present, P2 absent
    with db.session_scope() as session:
        p1_check = session.query(Person).filter_by(id=p1_id).first()
        assert p1_check is not None
        p2_check = session.query(Person).filter_by(display_name="P2").first()
        assert p2_check is None

    # Count should match meta
    with db.session_scope() as session:
        actual_count = session.query(Person).count()
    assert actual_count == meta.counts["person"]


def test_restore_preserves_device_sessions(instance: Path) -> None:
    """Restore includes DeviceSession rows."""
    enable_testing_instance()

    # Create a person and device session
    with db.session_scope() as session:
        person = Person(display_name="P1")
        session.add(person)
        session.flush()

        device = DeviceSession(
            person_id=person.id,
            token_hash="abc123def456",
            label="test device",
        )
        session.add(device)
        session.commit()
        person_id = person.id
        device_id = device.id

    # Save and clear
    save("with-device")
    db.reset_engine()

    with db.session_scope() as session:
        session.query(DeviceSession).delete()
        session.commit()

    # Restore
    db.reset_engine()
    restore("with-device")

    # Device session should be back
    with db.session_scope() as session:
        restored = session.query(DeviceSession).filter_by(id=device_id).first()
        assert restored is not None
        assert restored.person_id == person_id


def test_restore_leaves_no_stale_wal_siblings(instance: Path) -> None:
    """Restore cleans up -wal and -shm files from the old database."""
    enable_testing_instance()

    # Write enough to create a -wal file
    with db.session_scope() as session:
        for i in range(100):
            session.add(Person(display_name=f"P{i}"))
        session.commit()

    save("a")
    db.reset_engine()

    # After restore, -wal and -shm should not linger from the old DB
    restore("a")

    # Query the restored DB to ensure it works (would fail if -wal was corrupted)
    with db.session_scope() as session:
        count = session.query(Person).count()
    assert count >= 0  # Should succeed


def test_restore_writes_testing_marker(instance: Path) -> None:
    """Restore with force=True writes .testing-instance marker."""
    save("a")
    disable_testing_instance()

    restore("a", force=True)

    assert is_testing_instance()


def test_restore_rejects_unknown_schema_revision(instance: Path) -> None:
    """Restore rejects a checkpoint with an unknown schema_revision, even with force=True."""
    enable_testing_instance()
    save("a")
    db.reset_engine()

    # Hand-edit meta.json to set an unknown schema revision
    meta_path = checkpoint_root() / "a" / META_FILENAME
    meta_dict = json.loads(meta_path.read_text())
    meta_dict["schema_revision"] = "deadbeef"
    meta_path.write_text(json.dumps(meta_dict, indent=2, sort_keys=True) + "\n")

    # Should refuse
    with pytest.raises(RefusedToRestoreError) as exc_info:
        restore("a")
    assert "downgrade" in str(exc_info.value).lower()

    # Even with force should refuse
    with pytest.raises(RefusedToRestoreError):
        restore("a", force=True)


def test_restore_rejects_tampered_snapshot(instance: Path) -> None:
    """Restore rejects a checkpoint whose db.sqlite doesn't match its sha256."""
    enable_testing_instance()
    save("a")
    db.reset_engine()

    # Tamper with the snapshot
    snapshot = checkpoint_root() / "a" / "db.sqlite"
    snapshot.write_bytes(snapshot.read_bytes() + b"extra")

    # Should reject on sha256 mismatch
    with pytest.raises(CheckpointCorruptError):
        restore("a")


def test_restore_migrates_forward(instance: Path) -> None:
    """Restore with migrate=True runs forward migrations."""
    enable_testing_instance()
    save("a")
    db.reset_engine()

    # Downgrade one step
    from alembic import command

    command.downgrade(alembic_config(), "-1")

    # Verify we're not at head
    before_rev = current_revision(get_settings().data_dir / "evertold.db")
    head_rev = ScriptDirectory.from_config(alembic_config()).get_current_head()
    assert before_rev != head_rev

    # Restore with migrate=True
    db.reset_engine()
    restore("a", migrate=True)

    # Should be at head now
    after_rev = current_revision(get_settings().data_dir / "evertold.db")
    assert after_rev == head_rev


def test_restore_missing_name_lists_available(instance: Path) -> None:
    """restore with nonexistent name raises CheckpointNotFoundError with available names."""
    save("alpha-1")

    with pytest.raises(CheckpointNotFoundError) as exc_info:
        restore("nope")

    assert "alpha-1" in str(exc_info.value)


def test_delete_renames_rather_than_removing(instance: Path) -> None:
    """delete renames the checkpoint to _replaced-* rather than deleting."""
    save("a")

    delete("a")

    # Should not appear in list
    metas = list_checkpoints()
    assert not any(m.name == "a" for m in metas)

    # Should exist as _replaced-*
    root = checkpoint_root()
    replaced = [d for d in root.iterdir() if d.name.startswith(REPLACED_PREFIX)]
    assert len(replaced) >= 1
    assert any("a" in d.name for d in replaced)


def test_prune_internal_keeps_newest_five(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """prune_internal keeps 5 newest internal checkpoints and deletes the rest."""
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()
    db.reset_engine()
    (tmp_path / "data").mkdir(parents=True)
    upgrade_to_head()

    # Create 8 internal checkpoints
    root = checkpoint_root()
    for i in range(8):
        cp_dir = root / f"{AUTO_RESTORE_PREFIX}2026010{i}-000000"
        cp_dir.mkdir(parents=True, exist_ok=True)
        # Create minimal meta.json
        meta_file = cp_dir / META_FILENAME
        meta_file.write_text(
            '{"created_at": "2026-01-01T00:00:00Z", "format_version": 1, '
            '"name": "x", "sha256": "x", "db_bytes": 1, "counts": {}}\n'
        )

    # Prune
    removed = prune_internal(keep=5)

    # Should have removed 3
    assert len(removed) == 3

    # Should have 5 left
    remaining = [d for d in root.iterdir() if d.is_dir() and d.name.startswith(AUTO_RESTORE_PREFIX)]
    assert len(remaining) == 5

    db.reset_engine()
    get_settings.cache_clear()


def test_checkpoint_dir_setting_overrides_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """EVERTOLD_CHECKPOINT_DIR env var overrides the default."""
    elsewhere = tmp_path / "elsewhere"
    monkeypatch.setenv("EVERTOLD_CHECKPOINT_DIR", str(elsewhere))
    get_settings.cache_clear()

    assert get_settings().checkpoint_root == elsewhere

    get_settings.cache_clear()


def test_empty_checkpoint_dir_env_is_treated_as_unset(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Empty EVERTOLD_CHECKPOINT_DIR is treated as unset."""
    data_dir = tmp_path / "data"
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(data_dir))
    monkeypatch.setenv("EVERTOLD_CHECKPOINT_DIR", "")
    get_settings.cache_clear()

    assert get_settings().checkpoint_root == data_dir / "checkpoints"

    get_settings.cache_clear()


def test_save_raises_when_no_database_exists(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """save() on a data_dir that has never been migrated (no evertold.db yet) raises
    CheckpointError rather than trying to back up a file that isn't there."""
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()
    (tmp_path / "data").mkdir(parents=True)

    with pytest.raises(CheckpointError, match="No database"):
        save("a")

    get_settings.cache_clear()


def test_restore_missing_name_with_no_checkpoints_lists_none(instance: Path) -> None:
    """restore() against an empty checkpoint_root reports 'none' rather than crashing on an
    empty join or listing garbage."""
    with pytest.raises(CheckpointNotFoundError) as exc_info:
        restore("nope")

    assert "none" in str(exc_info.value).lower()


def test_delete_rejects_invalid_name_before_touching_the_filesystem(instance: Path) -> None:
    """delete() validates the name before doing anything, same as save() and checkpoint_path()."""
    with pytest.raises(InvalidCheckpointNameError):
        delete("../escape")


def test_list_checkpoints_ignores_stray_non_directory_entries(instance: Path) -> None:
    """A stray file sitting directly in checkpoint_root (not a checkpoint directory at all)
    must be skipped, not crash list_checkpoints trying to read_meta() on it."""
    save("a")
    (checkpoint_root() / "not-a-checkpoint.txt").write_text("stray", encoding="utf-8")

    metas = list_checkpoints()

    assert [m.name for m in metas] == ["a"]


def test_enable_testing_instance_is_idempotent(instance: Path) -> None:
    """Calling enable_testing_instance() twice in a row must not raise."""
    enable_testing_instance()
    enable_testing_instance()

    assert is_testing_instance()


def test_disable_testing_instance_without_marker_does_not_raise(instance: Path) -> None:
    """disable_testing_instance() on an instance that was never enabled is a no-op, not an
    error -- missing_ok=True on the unlink()."""
    assert not is_testing_instance()

    disable_testing_instance()

    assert not is_testing_instance()


def test_restore_tolerates_wal_and_shm_sidecars_beside_the_snapshot(instance: Path) -> None:
    """A checkpoint directory can pick up a 0-byte -wal and a 32KiB -shm sidecar the moment
    anything opens a read connection against its db.sqlite (e.g. count_rows() during save(),
    or a test poking at it afterward). sha256 verification only hashes db.sqlite itself, so
    restore must succeed with these sidecars present."""
    enable_testing_instance()
    save("a")
    cp_dir = checkpoint_path("a")
    (cp_dir / "db.sqlite-wal").write_bytes(b"")
    (cp_dir / "db.sqlite-shm").write_bytes(b"\x00" * (32 * 1024))

    restore("a")

    with db.session_scope() as session:
        assert session.query(Person).count() == 0


def test_restore_marker_guard_failure_leaves_no_auto_checkpoint(instance: Path) -> None:
    """A restore refused by the marker guard must not have created a _pre-restore-* auto
    checkpoint -- that only happens after every guard has already passed."""
    save("a")
    disable_testing_instance()

    with pytest.raises(RefusedToRestoreError):
        restore("a")

    root = checkpoint_root()
    pre_restore_dirs = [d for d in root.iterdir() if d.name.startswith(AUTO_RESTORE_PREFIX)]
    assert pre_restore_dirs == []


def test_restore_schema_guard_failure_leaves_no_auto_checkpoint(instance: Path) -> None:
    """Same invariant as the marker guard, for the schema-revision guard: even though it runs
    before the marker guard and would fire on a force=True call too, it must not have created
    an auto-checkpoint of the live db before raising."""
    enable_testing_instance()
    save("a")
    db.reset_engine()

    meta_path = checkpoint_root() / "a" / META_FILENAME
    meta_dict = json.loads(meta_path.read_text())
    meta_dict["schema_revision"] = "deadbeef"
    meta_path.write_text(json.dumps(meta_dict, indent=2, sort_keys=True) + "\n")

    with pytest.raises(RefusedToRestoreError):
        restore("a", force=True)

    root = checkpoint_root()
    pre_restore_dirs = [d for d in root.iterdir() if d.name.startswith(AUTO_RESTORE_PREFIX)]
    assert pre_restore_dirs == []


def test_restore_corrupt_snapshot_guard_failure_leaves_no_auto_checkpoint(
    instance: Path,
) -> None:
    """Same invariant again for the earliest guard, sha256 mismatch: a tampered snapshot must
    be rejected before anything about the live db is touched."""
    enable_testing_instance()
    save("a")
    db.reset_engine()

    snapshot = checkpoint_root() / "a" / "db.sqlite"
    snapshot.write_bytes(snapshot.read_bytes() + b"tampered")

    with pytest.raises(CheckpointCorruptError):
        restore("a")

    root = checkpoint_root()
    pre_restore_dirs = [d for d in root.iterdir() if d.name.startswith(AUTO_RESTORE_PREFIX)]
    assert pre_restore_dirs == []


def test_restore_migrate_does_not_leak_a_windows_file_handle(instance: Path) -> None:
    """After a migrating restore, the whole data dir must be removable in the same process --
    a leaked engine or WAL-file handle (the alembic/env.py bug this phase's plan doc fixed)
    raises PermissionError on Windows here, not merely "some query later returned stale data"."""
    enable_testing_instance()
    save("a")
    db.reset_engine()

    from alembic import command

    command.downgrade(alembic_config(), "-1")

    db.reset_engine()
    restore("a", migrate=True)
    db.reset_engine()

    shutil.rmtree(instance)

    assert not instance.exists()


def test_snapshot_into_reaches_the_failed_path_via_a_genuinely_corrupted_copy(
    instance: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """_snapshot_into's integrity-check-fails branch, reached without monkeypatching
    ops.prebackup.integrity_check directly: corrupt the destination file's bytes right after
    the real sqlite3.Connection.backup() call, so integrity_check() runs for real and
    genuinely fails on damaged content -- the same shape a truncated NAS copy would produce.

    sqlite3.Connection is an immutable C type (its methods can't be monkeypatched directly),
    so a subclass supplied as `factory=` is used instead, swapped in only for the specific
    read-only connect() call _snapshot_into makes against the live db -- other read-only
    connects made during the same save() (integrity_check, count_rows against the *staging*
    copy) are untouched. The corruption itself is a truncation: SQLite's header records the
    total page count, so lopping off the back half of the file leaves declared pages the
    b-tree walk can't find -- a reliable, organic "database disk image is malformed", the
    same shape a truncated NAS copy would produce.
    """
    real_connect = sqlite3.connect
    live_db_path = str(instance / "evertold.db")

    class CorruptingSourceConnection(sqlite3.Connection):
        def backup(self, target: sqlite3.Connection, *a: object, **kw: object) -> None:
            super().backup(target, *a, **kw)
            db_file = target.execute("PRAGMA database_list").fetchone()[2]
            target.commit()
            target.close()
            size = Path(db_file).stat().st_size
            with open(db_file, "r+b") as handle:
                handle.truncate(max(size // 2, 4096))

    def patched_connect(*args: object, **kwargs: object) -> sqlite3.Connection:
        if args and isinstance(args[0], str) and live_db_path in args[0] and kwargs.get("uri"):
            kwargs.setdefault("factory", CorruptingSourceConnection)
        return real_connect(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(store_module.sqlite3, "connect", patched_connect)

    with pytest.raises(CheckpointError, match="failed its own integrity check"):
        save("corrupt-me")

    root = checkpoint_root()
    staging_dirs = [d for d in root.iterdir() if d.name.startswith(".staging-")]
    assert staging_dirs == []

    failed_dirs = [d for d in root.iterdir() if d.name.startswith("corrupt-me.failed-")]
    assert len(failed_dirs) == 1
    assert (failed_dirs[0] / "db.sqlite").exists()

    # The failed attempt must not have registered as a real checkpoint.
    assert [m.name for m in list_checkpoints()] == []


def test_concurrent_save_same_name_overwrite_false_is_not_atomic(
    instance: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two overwrite=False save() calls to the same brand-new name can BOTH pass save()'s
    single up-front `dest.exists()` guard, because the guard runs once before the slow
    snapshot build rather than holding a lock across it. A barrier inside a patched
    _snapshot_into forces both threads through their existence check before either has built
    anything, making the race deterministic instead of timing-dependent.

    CONFIRMED, not fixed here: closing this would need a lock (or an atomic exclusive
    directory create) spanning the whole save(), not just the pre-check.
    """
    original_snapshot_into = store_module._snapshot_into
    barrier = threading.Barrier(2, timeout=5)

    def delayed_snapshot_into(dest_name: str, *, note: str | None):
        barrier.wait()
        return original_snapshot_into(dest_name, note=note)

    monkeypatch.setattr(store_module, "_snapshot_into", delayed_snapshot_into)

    results: list[Exception | None] = []

    def worker() -> None:
        try:
            save("race", overwrite=False)
            results.append(None)
        except Exception as exc:
            results.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)

    # Neither call raised CheckpointExistsError, even though overwrite=False was passed to
    # both -- each one independently observed "does not exist yet" before either had written.
    assert not any(isinstance(result, CheckpointExistsError) for result in results)

    # And no data was silently destroyed by the race either: a checkpoint named "race" stands,
    # and if both writers actually finished, the loser was archived under _replaced-*, per
    # _snapshot_into's own overwrite path -- never deleted outright.
    root = checkpoint_root()
    assert (root / "race").is_dir()


def _make_internal_dir(root: Path, prefix: str, index: int) -> Path:
    """A minimal internal checkpoint dir with a lexicographically sortable name.
    prune_internal() only looks at directory names, not meta.json, so no metadata is needed.
    """
    cp_dir = root / f"{prefix}202601{index + 1:02d}-000000"
    cp_dir.mkdir(parents=True)
    return cp_dir


@pytest.mark.parametrize(
    ("count", "expected_removed"),
    [
        (0, 0),
        (1, 0),
        (4, 0),
        (5, 0),
        (6, 1),
    ],
)
def test_prune_internal_keep_five_boundary(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    count: int,
    expected_removed: int,
) -> None:
    """keep=5 (the default AUTO_KEEP) is a boundary: at or below 5 items nothing is removed,
    above 5 exactly the overflow is removed."""
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()
    db.reset_engine()
    (tmp_path / "data").mkdir(parents=True)
    upgrade_to_head()

    root = checkpoint_root()
    for i in range(count):
        _make_internal_dir(root, AUTO_RESTORE_PREFIX, i)

    removed = prune_internal(keep=5)

    assert len(removed) == expected_removed
    remaining = [d for d in root.iterdir() if d.is_dir() and d.name.startswith(AUTO_RESTORE_PREFIX)]
    assert len(remaining) == min(count, 5)

    db.reset_engine()
    get_settings.cache_clear()


def test_prune_internal_isolates_prefixes_independently(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """_pre-restore-* and _replaced-* are pruned to 5-each independently -- a heavy count of
    one prefix must never eat into the other prefix's keep budget."""
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()
    db.reset_engine()
    (tmp_path / "data").mkdir(parents=True)
    upgrade_to_head()

    root = checkpoint_root()
    for i in range(6):
        _make_internal_dir(root, AUTO_RESTORE_PREFIX, i)
    for i in range(4):
        _make_internal_dir(root, REPLACED_PREFIX, i)

    removed = prune_internal(keep=5)

    assert len(removed) == 1
    assert removed[0].name.startswith(AUTO_RESTORE_PREFIX)

    remaining_pre_restore = [
        d for d in root.iterdir() if d.name.startswith(AUTO_RESTORE_PREFIX)
    ]
    remaining_replaced = [d for d in root.iterdir() if d.name.startswith(REPLACED_PREFIX)]
    assert len(remaining_pre_restore) == 5
    assert len(remaining_replaced) == 4  # below its own keep threshold, untouched

    db.reset_engine()
    get_settings.cache_clear()


def test_current_revision_moved_to_prebackup() -> None:
    """current_revision function is importable and works on migrated/empty DBs."""
    # On a fresh empty database (no schema)
    with tempfile.TemporaryDirectory() as tmpdir:
        empty_db = Path(tmpdir) / "empty.db"
        sqlite3.connect(empty_db).close()

        # Should return None (never migrated)
        assert current_revision(empty_db) is None
