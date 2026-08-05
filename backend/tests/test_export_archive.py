"""`export/archive.py`: byte-identity is the whole point of this module."""

import zipfile
from pathlib import Path

from evertold.export.archive import FIXED_DATE_TIME, write_archive
from evertold.export.manifest import ALL_MEMBERS

_MEMBERS = [(name, f"content for {name}".encode()) for name in ALL_MEMBERS]


def test_write_archive_is_byte_identical(tmp_path: Path) -> None:
    first = write_archive(tmp_path / "first.zip", _MEMBERS)
    second = write_archive(tmp_path / "second.zip", _MEMBERS)

    assert first.read_bytes() == second.read_bytes()


def test_write_archive_pins_timestamps(tmp_path: Path) -> None:
    target = write_archive(tmp_path / "archive.zip", _MEMBERS)

    with zipfile.ZipFile(target) as zf:
        infos = zf.infolist()

    assert infos
    for info in infos:
        assert info.date_time == FIXED_DATE_TIME
        assert info.create_system == 3


def test_write_archive_preserves_member_order(tmp_path: Path) -> None:
    target = write_archive(tmp_path / "archive.zip", _MEMBERS)

    with zipfile.ZipFile(target) as zf:
        names = zf.namelist()

    assert names == list(ALL_MEMBERS)


def test_write_archive_with_no_members(tmp_path: Path) -> None:
    """Boundary: an empty member list should produce a valid, empty zip, not raise."""
    target = write_archive(tmp_path / "empty.zip", [])

    with zipfile.ZipFile(target) as zf:
        assert zf.namelist() == []
