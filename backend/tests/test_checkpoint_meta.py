"""Tests for evertold.checkpoint.meta: metadata and file hashing."""

import hashlib
import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest

from evertold.checkpoint.meta import (
    CheckpointCorruptError,
    CheckpointMeta,
    count_rows,
    read_meta,
    sha256_file,
    to_json,
    write_meta,
)
from evertold.migrations import upgrade_to_head
from evertold.models.base import utcnow


def test_sha256_file_streams_large_file(tmp_path: Path) -> None:
    """3 MiB of random bytes matches hashlib.sha256 on the file."""
    test_file = tmp_path / "large.bin"
    # 3 MiB of pseudo-random data
    data = b"\x00" * (1024 * 1024) + b"\xff" * (1024 * 1024) + b"\xaa" * (1024 * 1024)
    test_file.write_bytes(data)

    result = sha256_file(test_file)
    expected = hashlib.sha256(data).hexdigest()

    assert result == expected


def test_meta_roundtrip_preserves_aware_utc(tmp_path: Path) -> None:
    """Build a CheckpointMeta with utcnow(), write, read, and verify awareness."""
    created = utcnow()
    meta = CheckpointMeta(
        name="test-checkpoint",
        created_at=created,
        schema_revision="abc123",
        sha256="deadbeef" * 8,
        db_bytes=12345,
        counts={"person": 5, "entry": 10},
        note="test note",
        source_host="testhost",
        git_commit="fedcba9",
    )

    write_meta(tmp_path, meta)
    read_back = read_meta(tmp_path)

    assert read_back == meta
    assert read_back.created_at.tzinfo is not None
    assert read_back.created_at.tzinfo == UTC


def test_read_meta_normalizes_naive_created_at(tmp_path: Path) -> None:
    """Hand-write meta.json with naive created_at; read_meta should return aware UTC."""
    meta_path = tmp_path / "meta.json"
    meta_path.write_text(
        json.dumps(
            {
                "name": "test",
                "created_at": "2026-01-15T12:00:00",  # no timezone
                "schema_revision": "abc",
                "sha256": "def",
                "db_bytes": 100,
                "counts": {"person": 1},
                "format_version": 1,
            },
            indent=2,
            sort_keys=True,
        )
        + "\n"
    )

    result = read_meta(tmp_path)

    assert result.created_at.tzinfo is not None
    assert result.created_at.tzinfo == UTC
    # The local time should be preserved (just UTC awareness added)
    assert result.created_at.hour == 12
    assert result.created_at.minute == 0


def test_read_meta_rejects_future_format_version(tmp_path: Path) -> None:
    """meta.json with format_version: 99 raises CheckpointCorruptError."""
    meta_path = tmp_path / "meta.json"
    meta_path.write_text(
        json.dumps(
            {
                "name": "test",
                "created_at": "2026-01-15T12:00:00Z",
                "schema_revision": "abc",
                "sha256": "def",
                "db_bytes": 100,
                "counts": {"person": 1},
                "format_version": 99,
            },
            indent=2,
            sort_keys=True,
        )
        + "\n"
    )

    with pytest.raises(CheckpointCorruptError) as exc_info:
        read_meta(tmp_path)

    assert "format_version" in str(exc_info.value).lower()
    assert "99" in str(exc_info.value)


def test_read_meta_rejects_malformed_json(tmp_path: Path) -> None:
    """meta.json with bare `{` raises CheckpointCorruptError, not JSONDecodeError."""
    meta_path = tmp_path / "meta.json"
    meta_path.write_text("{")

    with pytest.raises(CheckpointCorruptError) as exc_info:
        read_meta(tmp_path)

    assert "Malformed" in str(exc_info.value)


def test_count_rows_quotes_reserved_table_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A migrated DB can count the 'grant' table (reserved name) without unquoted error."""
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    (tmp_path / "data").mkdir(parents=True)

    from evertold.config import get_settings

    get_settings.cache_clear()
    upgrade_to_head()

    db_path = tmp_path / "data" / "evertold.db"
    counts = count_rows(db_path)

    # Verify that "grant" was counted without raising; should have count 0 for fresh DB
    assert "grant" in counts
    assert counts["grant"] == 0
    assert isinstance(counts["grant"], int)


def test_read_meta_rejects_unparsable_created_at(tmp_path: Path) -> None:
    """A non-ISO created_at string must raise CheckpointCorruptError, not a bare ValueError.

    list_checkpoints() only catches `(CheckpointCorruptError, OSError)` when skipping a bad
    checkpoint -- an uncaught ValueError from here would crash the whole listing instead of
    just excluding this one entry.
    """
    meta_path = tmp_path / "meta.json"
    meta_path.write_text(
        json.dumps(
            {
                "name": "test",
                "created_at": "not-a-real-timestamp",
                "schema_revision": "abc",
                "sha256": "def",
                "db_bytes": 100,
                "counts": {"person": 1},
                "format_version": 1,
            }
        )
    )

    with pytest.raises(CheckpointCorruptError) as exc_info:
        read_meta(tmp_path)

    assert "created_at" in str(exc_info.value)


def test_read_meta_rejects_non_string_created_at(tmp_path: Path) -> None:
    """created_at as a JSON number (not a string) hits datetime.fromisoformat's TypeError
    path, which must also be wrapped as CheckpointCorruptError rather than escaping raw."""
    meta_path = tmp_path / "meta.json"
    meta_path.write_text(
        json.dumps(
            {
                "name": "test",
                "created_at": 12345,
                "schema_revision": "abc",
                "sha256": "def",
                "db_bytes": 100,
                "counts": {"person": 1},
                "format_version": 1,
            }
        )
    )

    with pytest.raises(CheckpointCorruptError):
        read_meta(tmp_path)


def test_read_meta_rejects_non_numeric_format_version(tmp_path: Path) -> None:
    """format_version as a string hits `format_version > FORMAT_VERSION`'s TypeError path
    (str vs int is unorderable), which must also raise CheckpointCorruptError."""
    meta_path = tmp_path / "meta.json"
    meta_path.write_text(
        json.dumps(
            {
                "name": "test",
                "created_at": "2026-01-15T12:00:00Z",
                "schema_revision": "abc",
                "sha256": "def",
                "db_bytes": 100,
                "counts": {"person": 1},
                "format_version": "one",
            }
        )
    )

    with pytest.raises(CheckpointCorruptError):
        read_meta(tmp_path)


def test_count_rows_partial_schema_missing_one_newer_table(tmp_path: Path) -> None:
    """A migrated-but-older schema (all counted tables except one newer one) records -1 only
    for the missing table, real counts for the rest -- distinct from the fully pre-schema
    (zero-table) case already covered above."""
    db_path = tmp_path / "partial.db"
    connection = sqlite3.connect(db_path)
    try:
        for table in (
            "person",
            "journal",
            "entry",
            "prompt",
            "life_fact",
            "audience",
            "grant",
            "device_session",
        ):
            connection.execute(f'CREATE TABLE "{table}" (id INTEGER PRIMARY KEY)')
        connection.execute('INSERT INTO "person" DEFAULT VALUES')
        connection.commit()
    finally:
        connection.close()

    counts = count_rows(db_path)

    assert counts["reaction"] == -1
    assert counts["person"] == 1
    assert counts["journal"] == 0


def test_count_rows_missing_table_records_minus_one(tmp_path: Path) -> None:
    """An empty SQLite file (no schema) records all counts as -1."""
    db_path = tmp_path / "empty.db"
    # Create a valid but empty database
    sqlite3.connect(db_path).close()

    counts = count_rows(db_path)

    # All tables should be -1 (table not found)
    expected_tables = {
        "person",
        "journal",
        "entry",
        "prompt",
        "life_fact",
        "audience",
        "grant",
        "reaction",
        "device_session",
    }
    for table in expected_tables:
        assert table in counts
        assert counts[table] == -1


def test_to_json_formatting(tmp_path: Path) -> None:
    """to_json produces valid JSON with sorted keys and a trailing newline."""
    meta = CheckpointMeta(
        name="test",
        created_at=datetime(2026, 1, 15, 12, 0, 0, tzinfo=UTC),
        schema_revision="abc",
        sha256="def",
        db_bytes=100,
        counts={"person": 1, "entry": 2},
    )

    result = to_json(meta)

    # Should end with newline
    assert result.endswith("\n")

    # Should be valid JSON
    parsed = json.loads(result)
    assert parsed["name"] == "test"
    assert parsed["created_at"] == "2026-01-15T12:00:00+00:00"

    # Should have sorted keys (check first few)
    lines = result.split("\n")
    # First line is {, second should be first key alphabetically
    assert "counts" in lines[1]


def test_write_meta_creates_file(tmp_path: Path) -> None:
    """write_meta creates a meta.json file in the given directory."""
    meta = CheckpointMeta(
        name="test",
        created_at=utcnow(),
        schema_revision=None,
        sha256="abc",
        db_bytes=999,
        counts={"person": 0},
    )

    result_path = write_meta(tmp_path, meta)

    assert result_path == tmp_path / "meta.json"
    assert result_path.exists()

    # Verify it's readable JSON
    parsed = json.loads(result_path.read_text())
    assert parsed["name"] == "test"
