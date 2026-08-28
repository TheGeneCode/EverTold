"""`export/archive.py`: byte-identity is the whole point of this module."""

import shutil
import zipfile
from pathlib import Path

import pytest

from evertold.attachments.blobs import CHUNK_BYTES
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


def test_write_archive_media_after_text_and_sorted(tmp_path: Path) -> None:
    """Media members appear after all text members and in ascending sorted order."""
    b_file = tmp_path / "b.bin"
    a_file = tmp_path / "a.bin"
    b_file.write_bytes(b"bbb")
    a_file.write_bytes(b"aaa")
    media = [("media/bbbb", b_file), ("media/aaaa", a_file)]

    target = write_archive(tmp_path / "archive.zip", _MEMBERS, media=media)

    with zipfile.ZipFile(target) as zf:
        names = zf.namelist()
    text_members = names[: len(ALL_MEMBERS)]
    media_members = names[len(ALL_MEMBERS) :]
    assert text_members == list(ALL_MEMBERS)
    assert media_members == ["media/aaaa", "media/bbbb"]


def test_write_archive_media_is_stored_not_deflated(tmp_path: Path) -> None:
    """Media members use ZIP_STORED; text members use ZIP_DEFLATED."""
    b_file = tmp_path / "b.bin"
    b_file.write_bytes(b"bbb")
    media = [("media/bbbb", b_file)]

    target = write_archive(tmp_path / "archive.zip", _MEMBERS, media=media)

    with zipfile.ZipFile(target) as zf:
        assert zf.getinfo("media/bbbb").compress_type == zipfile.ZIP_STORED
        assert zf.getinfo("journal.md").compress_type == zipfile.ZIP_DEFLATED


def test_write_archive_media_bytes_round_trip(tmp_path: Path) -> None:
    """Media member bytes survive being written and read back."""
    a_file = tmp_path / "a.bin"
    a_file.write_bytes(b"aaa")
    media = [("media/aaaa", a_file)]

    target = write_archive(tmp_path / "archive.zip", _MEMBERS, media=media)

    with zipfile.ZipFile(target) as zf:
        assert zf.read("media/aaaa") == b"aaa"


def test_write_archive_media_none_same_as_empty_list(tmp_path: Path) -> None:
    """Writing with media=None produces the same bytes as media=[]."""
    target1 = write_archive(tmp_path / "archive1.zip", _MEMBERS)
    target2 = write_archive(tmp_path / "archive2.zip", _MEMBERS, media=[])

    assert target1.read_bytes() == target2.read_bytes()


def test_write_archive_streams_media_in_chunk_bytes_pieces(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`write_archive`'s whole memory-safety claim ("nothing is ever read whole into memory")
    rests entirely on `shutil.copyfileobj(..., length=CHUNK_BYTES)` — a future edit that
    dropped the `length=` kwarg (defaulting to `copyfileobj`'s own much larger buffer) or
    swapped it for `dest.write(src.read())` would silently break that invariant with no
    existing test catching it, since every other test here only checks the *bytes*, never how
    they were moved. Spying on `shutil.copyfileobj` itself, rather than measuring peak memory,
    is deterministic and fast."""
    calls: list[int] = []
    original = shutil.copyfileobj

    def spy(fsrc: object, fdst: object, length: int = 0) -> None:
        calls.append(length)
        original(fsrc, fdst, length=length)

    monkeypatch.setattr(shutil, "copyfileobj", spy)

    source = tmp_path / "photo.bin"
    source.write_bytes(b"x" * (3 * CHUNK_BYTES + 17))
    media = [("media/" + "a" * 64, source)]

    target = write_archive(tmp_path / "archive.zip", _MEMBERS, media=media)

    assert calls == [CHUNK_BYTES]  # one media member -> exactly one copyfileobj call
    with zipfile.ZipFile(target) as zf:
        assert len(zf.read("media/" + "a" * 64)) == 3 * CHUNK_BYTES + 17
