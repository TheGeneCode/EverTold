"""The migration safety gate: verified backup, refusal on failure, pruning."""

import pathlib
import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import genekit.sqlite_snapshot as sqlite_snapshot
import pytest
from alembic.script import ScriptDirectory
from conftest import insert_orphan_entry, run_migrations
from genekit.sqlite_snapshot import SqliteVerificationError

from evertold import db
from evertold.config import get_settings
from evertold.migrations import alembic_config
from evertold.models import Entry, Journal, Person
from evertold.ops.migrate import main
from evertold.ops.prebackup import (
    PreBackupError,
    backup_filename,
    current_revision,
    integrity_check,
    make_backup,
    prune,
)


def _fail_copy_verification(path: Path, **_kwargs: object) -> None:
    raise SqliteVerificationError(path, "forced failure")


def _head_revision() -> str:
    return ScriptDirectory.from_config(alembic_config()).get_current_head()


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Points EVERTOLD_DATA_DIR at an isolated tmp dir, matching conftest's client/db_session
    fixtures' setenv + cache_clear + reset_engine pattern."""
    target = tmp_path / "data"
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(target))
    get_settings.cache_clear()
    db.reset_engine()
    try:
        yield target
    finally:
        db.reset_engine()
        get_settings.cache_clear()


@pytest.fixture
def migrated_data_dir(data_dir: Path) -> Path:
    """`data_dir`, already migrated to head -- the shape `main()` expects to find at boot."""
    run_migrations()
    db.reset_engine()
    return data_dir


def test_fresh_install_migrates_without_a_backup(data_dir: Path) -> None:
    result = main()

    assert result == 0
    db_path = data_dir / "evertold.db"
    assert db_path.exists()
    assert current_revision(db_path) == _head_revision()
    pre_dir = data_dir / "pre-migration"
    assert not pre_dir.exists() or list(pre_dir.iterdir()) == []


def test_backup_is_written_before_migrating(migrated_data_dir: Path) -> None:
    with db.session_scope() as session:
        person = Person(display_name="Nan")
        session.add(person)
        session.flush()
        journal = Journal(journaler_person_id=person.id, title="J")
        session.add(journal)
        session.flush()
        session.add(Entry(journal_id=journal.id, body="one memory"))
        session.commit()
    db.reset_engine()

    result = main()

    assert result == 0
    pre_dir = migrated_data_dir / "pre-migration"
    copies = list(pre_dir.glob("*.db"))
    assert len(copies) == 1
    ok, detail = integrity_check(copies[0])
    assert ok, detail


def test_backup_captures_unwal_checkpointed_writes(migrated_data_dir: Path) -> None:
    db_path = migrated_data_dir / "evertold.db"
    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("UPDATE rev_counter SET value = 42 WHERE id = 1")
    conn.commit()
    try:
        # The writer connection stays open through the backup: closing the last connection
        # to a WAL database can trigger an automatic checkpoint, which would fold this write
        # into the main file and defeat the point of the test.
        backup_path = make_backup(db_path, migrated_data_dir / "backups")
    finally:
        conn.close()

    check = sqlite3.connect(str(backup_path))
    try:
        value = check.execute("SELECT value FROM rev_counter WHERE id = 1").fetchone()[0]
    finally:
        check.close()
    assert value == 42


def test_migration_refused_when_backup_dir_is_unwritable(
    migrated_data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = migrated_data_dir / "evertold.db"
    before = current_revision(db_path)
    original_mkdir = pathlib.Path.mkdir

    def fake_mkdir(self: pathlib.Path, *args: object, **kwargs: object) -> None:
        if self.name == "pre-migration":
            raise OSError("disk full")
        original_mkdir(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(pathlib.Path, "mkdir", fake_mkdir)

    result = main()

    assert result == 2
    assert current_revision(db_path) == before


def test_migration_refused_when_the_copy_fails_verification(
    migrated_data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = migrated_data_dir / "evertold.db"
    before = current_revision(db_path)
    # Forces genekit's own copy verification (the documented seam) to fail. The source check
    # goes through evertold's `integrity_check` binding in `migrate.py`, which is unaffected
    # and still runs for real.
    monkeypatch.setattr(sqlite_snapshot, "verify_sqlite", _fail_copy_verification)

    result = main()

    assert result == 2
    assert current_revision(db_path) == before
    pre_migration = migrated_data_dir / "pre-migration"
    assert len(list(pre_migration.glob("*.db.failed"))) == 1
    assert list(pre_migration.glob("*.db")) == []


def test_migration_refused_on_a_damaged_source(
    migrated_data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = migrated_data_dir / "evertold.db"
    real_integrity_check = integrity_check

    def fake_integrity_check(path: Path) -> tuple[bool, str]:
        if path == db_path:
            return False, "forced source damage"
        return real_integrity_check(path)

    # Only the source check (migrate.py's binding) is faked as damaged. The copy is verified
    # inside genekit and passes for real -- the one scenario that reaches exit code 3.
    monkeypatch.setattr("evertold.ops.migrate.integrity_check", fake_integrity_check)

    result = main()

    assert result == 3
    copies = list((migrated_data_dir / "pre-migration").glob("*.db"))
    assert len(copies) == 1
    log_text = (migrated_data_dir / "logs" / "evertold.log").read_text(encoding="utf-8")
    assert copies[0].name in log_text


def test_upgrade_is_not_called_when_the_gate_fails(
    migrated_data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _boom() -> None:
        raise AssertionError("upgrade_to_head must not be called when the gate fails")

    monkeypatch.setattr("evertold.ops.migrate.upgrade_to_head", _boom)
    monkeypatch.setattr(sqlite_snapshot, "verify_sqlite", _fail_copy_verification)

    result = main()

    assert result == 2


def test_prune_keeps_the_newest_n(tmp_path: Path) -> None:
    dest = tmp_path / "pre-migration"
    dest.mkdir()
    names = [f"202601{day:02d}T000000Z-rev.db" for day in range(1, 16)]
    for name in names:
        (dest / name).write_bytes(b"x")

    removed = prune(dest, 10)

    remaining = sorted(p.name for p in dest.glob("*.db"))
    assert remaining == sorted(names)[-10:]
    assert len(removed) == 5


def test_prune_survives_an_undeletable_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dest = tmp_path / "pre-migration"
    dest.mkdir()
    names = [f"202601{day:02d}T000000Z-rev.db" for day in range(1, 13)]
    for name in names:
        (dest / name).write_bytes(b"x")
    doomed_name = sorted(names)[0]
    original_unlink = pathlib.Path.unlink

    def fake_unlink(self: pathlib.Path, *args: object, **kwargs: object) -> None:
        if self.name == doomed_name:
            raise OSError("locked")
        original_unlink(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(pathlib.Path, "unlink", fake_unlink)

    removed = prune(dest, 10)

    assert doomed_name not in {p.name for p in removed}
    remaining = {p.name for p in dest.glob("*.db")}
    assert doomed_name in remaining
    assert len(remaining) == 11


def test_prune_on_a_missing_directory(tmp_path: Path) -> None:
    missing = tmp_path / "nope"

    result = prune(missing, 10)

    assert result == []
    assert not missing.exists()


def test_prune_is_a_no_op_when_fewer_files_than_keep(tmp_path: Path) -> None:
    dest = tmp_path / "pre-migration"
    dest.mkdir()
    names = [f"202601{day:02d}T000000Z-rev.db" for day in range(1, 4)]
    for name in names:
        (dest / name).write_bytes(b"x")

    removed = prune(dest, 10)

    assert removed == []
    assert {p.name for p in dest.glob("*.db")} == set(names)


def test_prune_keep_zero_deletes_everything(tmp_path: Path) -> None:
    dest = tmp_path / "pre-migration"
    dest.mkdir()
    names = [f"202601{day:02d}T000000Z-rev.db" for day in range(1, 4)]
    for name in names:
        (dest / name).write_bytes(b"x")

    removed = prune(dest, 0)

    assert len(removed) == 3
    assert list(dest.glob("*.db")) == []


def test_integrity_check_detects_a_foreign_key_violation(migrated_data_dir: Path) -> None:
    db_path = migrated_data_dir / "evertold.db"
    insert_orphan_entry(db_path)

    ok, detail = integrity_check(db_path)

    assert ok is False
    assert "foreign_key_check" in detail


def test_integrity_check_on_a_non_database_file(tmp_path: Path) -> None:
    bogus = tmp_path / "not-a-database.db"
    bogus.write_text("hello, this is not a sqlite file", encoding="utf-8")

    ok, detail = integrity_check(bogus)

    assert ok is False
    assert detail


def test_integrity_check_on_a_missing_file(tmp_path: Path) -> None:
    """`sqlite3.connect(..., mode=ro)` fails at connect-time (not execute-time) for a path
    that does not exist -- that connect() call must stay inside integrity_check's own
    try/except or this returns an unhandled sqlite3.OperationalError instead of (False, ...),
    breaking the module docstring's promise that "a file too damaged to even open" is
    reported here."""
    missing = tmp_path / "does-not-exist.db"

    ok, detail = integrity_check(missing)

    assert ok is False
    assert "could not open" in detail


def test_integrity_check_on_a_directory_path(tmp_path: Path) -> None:
    """Same connect-time failure class as the missing-file case, via a different OS error."""
    a_directory = tmp_path / "oops-a-directory"
    a_directory.mkdir()

    ok, detail = integrity_check(a_directory)

    assert ok is False
    assert "could not open" in detail


def test_backup_filename_falls_back_to_unknown_for_none_revision() -> None:
    name = backup_filename(None, now=datetime(2026, 1, 1, tzinfo=UTC))

    assert name == "20260101T000000Z-unknown.db"


def test_backup_filename_sorts_chronologically() -> None:
    base = datetime(2026, 1, 1, tzinfo=UTC)
    names = [
        backup_filename("rev1", now=base),
        backup_filename("rev2", now=base + timedelta(hours=1)),
        backup_filename("rev3", now=base + timedelta(days=1)),
    ]

    assert sorted(names) == names


def test_current_revision_is_none_before_first_migration(tmp_path: Path) -> None:
    db_path = tmp_path / "fresh.db"
    conn = sqlite3.connect(str(db_path))
    conn.execute("CREATE TABLE placeholder (id INTEGER PRIMARY KEY)")
    conn.commit()
    conn.close()

    assert current_revision(db_path) is None


def test_current_revision_is_none_when_alembic_version_table_is_empty(tmp_path: Path) -> None:
    """A `SELECT ... fetchone()` on a zero-row table returns None, not an IndexError -- the
    `row[0] if row else None` guard has to hold for this shape too, distinct from the
    "table does not exist" case already covered above."""
    db_path = tmp_path / "empty-version.db"
    conn = sqlite3.connect(str(db_path))
    conn.execute("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)")
    conn.commit()
    conn.close()

    assert current_revision(db_path) is None


def test_make_backup_raises_pre_backup_error_when_verification_fails(
    migrated_data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Direct unit coverage of `make_backup` itself, independent of `main()`'s exit codes."""
    monkeypatch.setattr(sqlite_snapshot, "verify_sqlite", _fail_copy_verification)

    with pytest.raises(PreBackupError, match="integrity check"):
        make_backup(migrated_data_dir / "evertold.db", migrated_data_dir / "pre-migration")


def test_make_backup_raises_pre_backup_error_when_source_is_missing(tmp_path: Path) -> None:
    """A nonexistent source path makes genekit raise FileNotFoundError. It must still surface
    as PreBackupError -- the contract every caller of make_backup (including main()'s except
    PreBackupError / except OSError pair) relies on -- not as a raw, unwrapped exception."""
    missing_source = tmp_path / "does-not-exist.db"

    with pytest.raises(PreBackupError, match="could not copy"):
        make_backup(missing_source, tmp_path / "pre-migration")


def test_make_backup_refuses_a_foreign_key_violating_source_and_keeps_the_evidence(
    migrated_data_dir: Path,
) -> None:
    """Wiring of `check_foreign_keys=True` and `keep_failed=True` into genekit: a source whose
    b-tree is sound but holds a dangling foreign key must be refused, and the evidence copy
    must sit at the path the error message names -- under `.failed`, where prune's `*.db`
    glob cannot mistake it for a good backup."""
    db_path = migrated_data_dir / "evertold.db"
    insert_orphan_entry(db_path)
    dest_dir = migrated_data_dir / "pre-migration"

    with pytest.raises(PreBackupError, match=r"foreign_key_check.*\(kept at ") as excinfo:
        make_backup(db_path, dest_dir)

    kept = list(dest_dir.glob("*.db.failed"))
    assert len(kept) == 1
    assert str(kept[0]) in str(excinfo.value)
    assert list(dest_dir.glob("*.db")) == []


def test_make_backup_refuses_a_same_second_destination_collision_without_overwriting(
    migrated_data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """genekit reserves the destination exclusively; its FileExistsError must be mapped to
    PreBackupError (callers catch only that and OSError-from-mkdir) and the earlier backup must
    survive byte for byte."""
    dest_dir = migrated_data_dir / "pre-migration"
    dest_dir.mkdir()
    fixed_name = "20260101T000000Z-head.db"
    existing = dest_dir / fixed_name
    existing.write_bytes(b"earlier backup")
    monkeypatch.setattr("evertold.ops.prebackup.backup_filename", lambda revision: fixed_name)

    with pytest.raises(PreBackupError, match="could not copy"):
        make_backup(migrated_data_dir / "evertold.db", dest_dir)

    assert existing.read_bytes() == b"earlier backup"
    assert [p.name for p in dest_dir.iterdir()] == [fixed_name]
