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


def test_concurrent_first_mints_from_a_second_process_can_diverge_from_the_persisted_file(
    _data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`_mint_lock` is a `threading.Lock`: in-process only. This simulates a *second OS
    process* — which never touches this process's lock at all — winning the write race
    between this call's tmp-write and its `tmp.replace(path)`. The caller still returns
    *its own* minted id even though a different id ends up persisted, because nothing
    outside this process is excluded from writing `path` concurrently. Two concurrent
    first-touch processes (e.g. two workers, or a second container pointed at the same
    data volume) can still walk away believing in two different instance identities. This
    is a residual, believed-acceptable gap given the single-Uvicorn-process deployment,
    not a regression of the in-process fix — see `test_concurrent_mints_from_many_threads_
    agree_on_one_id` for the in-process guarantee the lock does provide."""
    path = instance_id_path()
    original_replace = Path.replace
    state = {"raced": False}

    def racing_replace(self: Path, target: Any) -> Path:
        result = original_replace(self, target)
        is_our_tmp = self.name.startswith(f"{path.name}.") and self.name.endswith(".tmp")
        if is_our_tmp and not state["raced"]:
            state["raced"] = True
            # A second process's own write-then-replace finishes a moment later, after this
            # call already decided (via its local `minted` variable) what it will return.
            # A real second process would use its own unique tmp name too; a fixed name
            # here is just the simplest way to land a write after ours.
            path.write_text("concurrent-winner", encoding="utf-8")
        return result

    monkeypatch.setattr(Path, "replace", racing_replace)

    returned = get_instance_id()
    persisted = path.read_text(encoding="utf-8")

    assert state["raced"], "test setup did not exercise the tmp-file replace path"
    assert returned != persisted
    assert persisted == "concurrent-winner"


def test_concurrent_mints_from_many_threads_agree_on_one_id(
    _data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The property `_mint_lock` exists to guarantee: every thread in this process that
    races `get_instance_id()` on first touch — before any file exists — must agree on the
    exact same id, and exactly one id must ever be persisted. A slow mint (simulated here)
    widens the window between the unlocked fast-path read and the lock acquisition, so
    without the lock (or with a broken double-check) this reliably produces divergent ids
    across threads instead of only rarely."""
    import threading
    from concurrent.futures import ThreadPoolExecutor

    import evertold.instance as instance_module

    original_new_id = instance_module.new_id

    def slow_new_id() -> str:
        threading.Event().wait(0.01)
        return original_new_id()

    monkeypatch.setattr(instance_module, "new_id", slow_new_id)

    barrier = threading.Barrier(8)

    def call() -> str:
        barrier.wait()
        return get_instance_id()

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: call(), range(8)))

    assert len(set(results)) == 1, f"threads disagreed on the instance id: {set(results)}"
    path = instance_id_path()
    assert path.read_text(encoding="utf-8") == results[0]
    # No stray unique-named tmp files left behind by threads that lost the lock race.
    assert list(path.parent.glob(f"{path.name}.*.tmp")) == []


def test_replace_failure_cleans_up_the_tmp_file(
    _data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`DataDirFile.read` now delegates to `genekit.atomic_write.atomic_write_bytes`, which
    wraps the write-then-replace in a try/except that unlinks the unique-named tmp file on
    any failure (disk full, permission error, an antivirus holding the handle open, ...)
    before re-raising. This replaces the previous version of this test, which documented the
    opposite as a known gap in the hand-rolled `NamedTemporaryFile` + `Path.replace` — every
    failed replace used to leak one orphaned tmp file, e.g. a scheduler thread retrying
    `get_instance_id()` on every cadence tick would accumulate one per attempt."""
    path = instance_id_path()
    original_replace = Path.replace

    def failing_replace(self: Path, target: Any) -> Path:
        if self.name.startswith(f"{path.name}.") and self.name.endswith(".tmp"):
            raise OSError("simulated disk-full during replace")
        return original_replace(self, target)

    monkeypatch.setattr(Path, "replace", failing_replace)

    with pytest.raises(OSError, match="simulated disk-full"):
        get_instance_id()

    assert not path.exists(), "a failed replace must not leave a half-written instance_id"
    orphans = list(path.parent.glob(f"{path.name}.*.tmp"))
    assert orphans == [], f"expected no orphaned tmp file, found {orphans}"
