"""Instance identity: minted on first read, stable after, corrupt files are replaced."""

from pathlib import Path
from typing import Any

import pytest

from evertold.config import get_settings
from evertold.instance import get_instance_id, instance_id_path


@pytest.fixture
def _data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    data_dir = tmp_path / "data"
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(data_dir))
    get_settings.cache_clear()
    yield data_dir
    get_settings.cache_clear()


def test_instance_id_is_created_on_first_read(_data_dir: Path) -> None:
    instance_id = get_instance_id()

    assert len(instance_id) == 36
    assert instance_id_path().read_text(encoding="utf-8") == instance_id


def test_instance_id_is_stable_across_calls(_data_dir: Path) -> None:
    first = get_instance_id()
    written_at = instance_id_path().stat().st_mtime_ns

    second = get_instance_id()

    assert second == first
    assert instance_id_path().stat().st_mtime_ns == written_at


def test_instance_id_survives_whitespace(_data_dir: Path) -> None:
    path = instance_id_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(" abc-123 \n", encoding="utf-8")

    assert get_instance_id() == "abc-123"


def test_instance_id_replaces_a_corrupt_file(_data_dir: Path) -> None:
    path = instance_id_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\x00" * 500)

    minted = get_instance_id()

    assert len(minted) == 36
    assert path.read_text(encoding="utf-8") == minted


def test_instance_id_accepts_exactly_64_chars(_data_dir: Path) -> None:
    path = instance_id_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    value = "a" * 64
    path.write_text(value, encoding="utf-8")

    assert get_instance_id() == value


def test_instance_id_replaces_65_chars(_data_dir: Path) -> None:
    """One char past the ceiling flips from "accepted as-is" to "treated as corrupt"."""
    path = instance_id_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("a" * 65, encoding="utf-8")

    minted = get_instance_id()

    assert minted != "a" * 65
    assert len(minted) == 36


def test_instance_id_accepts_64_chars_after_stripping_surrounding_whitespace(
    _data_dir: Path,
) -> None:
    """Whitespace is stripped before the length check, so padding must not push it over."""
    path = instance_id_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    value = "b" * 64
    path.write_text(f"  {value}  \n", encoding="utf-8")

    assert get_instance_id() == value


def test_instance_id_empty_file_is_reminted(_data_dir: Path) -> None:
    path = instance_id_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("", encoding="utf-8")

    minted = get_instance_id()

    assert len(minted) == 36
    assert path.read_text(encoding="utf-8") == minted


def test_instance_id_whitespace_only_file_is_reminted(_data_dir: Path) -> None:
    path = instance_id_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("   \n\t  ", encoding="utf-8")

    minted = get_instance_id()

    assert len(minted) == 36


def test_instance_id_invalid_utf8_bytes_are_reminted(_data_dir: Path) -> None:
    """A `UnicodeDecodeError` on read must be treated the same as a missing file, not crash."""
    path = instance_id_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\xff\xfe\x00\x01")

    minted = get_instance_id()

    assert len(minted) == 36
    assert path.read_text(encoding="utf-8") == minted


def test_instance_id_path_occupied_by_a_directory_raises(_data_dir: Path) -> None:
    """`read_text` on a directory is caught as OSError, but the subsequent `tmp.replace(path)`
    is not guarded: replacing an existing directory with a file is itself an OSError on both
    POSIX and Windows, so this crashes instead of degrading gracefully."""
    path = instance_id_path()
    path.mkdir(parents=True)

    with pytest.raises(OSError):
        get_instance_id()


def test_concurrent_first_mints_can_diverge_from_the_persisted_file(
    _data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No file lock guards mint-then-write: this simulates a second process winning the
    write race between this call's tmp-write and its `tmp.replace(path)`. The caller still
    returns *its own* minted id even though a different id ends up persisted — so two
    concurrent first callers can walk away believing in two different instance identities,
    and the one embedded in an in-flight export may not match what a later read returns."""
    path = instance_id_path()
    original_replace = Path.replace
    state = {"raced": False}

    def racing_replace(self: Path, target: Any) -> Path:
        result = original_replace(self, target)
        if self.name == "instance_id.tmp" and not state["raced"]:
            state["raced"] = True
            # A second process's own write-then-replace finishes a moment later, after this
            # call already decided (via its local `minted` variable) what it will return.
            path.write_text("concurrent-winner", encoding="utf-8")
        return result

    monkeypatch.setattr(Path, "replace", racing_replace)

    returned = get_instance_id()
    persisted = path.read_text(encoding="utf-8")

    assert state["raced"], "test setup did not exercise the tmp-file replace path"
    assert returned != persisted
    assert persisted == "concurrent-winner"
