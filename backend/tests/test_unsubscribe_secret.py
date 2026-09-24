"""The unsubscribe HMAC key: minted on first read, stable after, never logged."""

import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest

from evertold.config import get_settings
from evertold.mail import secret as secret_module
from evertold.mail.secret import get_unsubscribe_secret, unsubscribe_secret_path


@pytest.fixture
def _data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    data_dir = tmp_path / "data"
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(data_dir))
    get_settings.cache_clear()
    yield data_dir
    get_settings.cache_clear()


def test_secret_is_created_on_first_read(_data_dir: Path) -> None:
    secret = get_unsubscribe_secret()

    assert isinstance(secret, bytes)
    assert len(secret) > 0
    assert unsubscribe_secret_path().exists()


def test_secret_is_stable_across_calls(_data_dir: Path) -> None:
    first = get_unsubscribe_secret()
    second = get_unsubscribe_secret()

    assert first == second


def test_secret_replaces_an_oversized_file(_data_dir: Path) -> None:
    path = unsubscribe_secret_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    oversized = "a" * 200
    path.write_text(oversized, encoding="utf-8")

    secret = get_unsubscribe_secret()

    assert secret.decode("utf-8") != oversized


def test_secret_is_never_logged(_data_dir: Path, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.DEBUG):
        secret = get_unsubscribe_secret()

    secret_str = secret.decode("utf-8")
    for record in caplog.records:
        assert secret_str not in record.getMessage()


def test_secret_accepts_exactly_128_chars(_data_dir: Path) -> None:
    """128 is `_MAX_SECRET_LEN`: a file at exactly that length must be trusted as-is, not
    treated as corrupted."""
    path = unsubscribe_secret_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    value = "a" * 128
    path.write_text(value, encoding="utf-8")

    secret = get_unsubscribe_secret()

    assert secret.decode("utf-8") == value


def test_secret_replaces_129_chars(_data_dir: Path) -> None:
    """One char past the ceiling flips from "accepted as-is" to "treated as corrupt"."""
    path = unsubscribe_secret_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("a" * 129, encoding="utf-8")

    secret = get_unsubscribe_secret()

    assert secret.decode("utf-8") != "a" * 129
    assert len(secret) > 0


def test_secret_whitespace_only_file_is_reminted(_data_dir: Path) -> None:
    path = unsubscribe_secret_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("   \n\t  ", encoding="utf-8")

    secret = get_unsubscribe_secret()

    assert len(secret) > 0
    assert path.read_text(encoding="utf-8") == secret.decode("utf-8")


def test_secret_invalid_utf8_bytes_are_reminted(_data_dir: Path) -> None:
    """A `UnicodeDecodeError` on read must be treated the same as a missing file, not crash."""
    path = unsubscribe_secret_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\xff\xfe\x00\x01")

    secret = get_unsubscribe_secret()

    assert len(secret) > 0
    assert path.read_text(encoding="utf-8") == secret.decode("utf-8")


def test_secret_never_logged_when_recovering_from_a_corrupted_file(
    _data_dir: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """The corrupted-file branch logs an extra warning line (path + label) that the plain
    first-mint path in `test_secret_is_never_logged` never exercises — check that line is
    equally silent about the value."""
    path = unsubscribe_secret_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("a" * 200, encoding="utf-8")

    with caplog.at_level(logging.DEBUG):
        secret = get_unsubscribe_secret()

    assert any("Ignoring an unreadable" in record.getMessage() for record in caplog.records)
    secret_str = secret.decode("utf-8")
    for record in caplog.records:
        assert secret_str not in record.getMessage()


def test_concurrent_mints_from_many_threads_agree_on_one_secret(
    _data_dir: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Mirrors `test_instance_id.py::test_concurrent_mints_from_many_threads_agree_on_one_id`
    but against `mail/secret.py`'s own `DataDirFile` instance — that instance has its own
    `_mint_lock`, so proving the lock works for `instance.py` does not prove it for this
    module too. A slow mint widens the window between the unlocked fast-path read and the
    lock acquisition, so a broken double-check would reliably produce divergent secrets
    across threads instead of only rarely. Also checks the secret leaks into no log line
    even under this race, closing the handoff's "already has a caplog test — check it's
    rigorous" note for the concurrent case specifically."""
    original_token_urlsafe = secret_module.secrets.token_urlsafe

    def slow_token_urlsafe(n: int) -> str:
        threading.Event().wait(0.01)
        return original_token_urlsafe(n)

    monkeypatch.setattr(secret_module.secrets, "token_urlsafe", slow_token_urlsafe)

    barrier = threading.Barrier(8)

    def call() -> bytes:
        barrier.wait()
        return get_unsubscribe_secret()

    with caplog.at_level(logging.DEBUG), ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: call(), range(8)))

    assert len(set(results)) == 1, "threads disagreed on the unsubscribe secret"
    path = unsubscribe_secret_path()
    assert path.read_text(encoding="utf-8") == results[0].decode("utf-8")
    # No stray unique-named tmp files left behind by threads that lost the lock race.
    assert list(path.parent.glob(f"{path.name}.*.tmp")) == []
    secret_str = results[0].decode("utf-8")
    for record in caplog.records:
        assert secret_str not in record.getMessage()


def test_secret_replace_failure_cleans_up_the_tmp_file(
    _data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Mirrors `test_instance_id.py::test_replace_failure_cleans_up_the_tmp_file` against
    `mail/secret.py`'s own `DataDirFile` instance. `DataDirFile.read` is shared code, but this
    consumer has its own `max_len` and `label` wired in at module scope — a regression that
    special-cased behaviour per label (or otherwise diverged the two call sites) would not
    necessarily show up in the `instance_id` test alone."""
    path = unsubscribe_secret_path()
    original_replace = Path.replace

    def failing_replace(self: Path, target: Any) -> Path:
        if self.name.startswith(f"{path.name}.") and self.name.endswith(".tmp"):
            raise OSError("simulated disk-full during replace")
        return original_replace(self, target)

    monkeypatch.setattr(Path, "replace", failing_replace)

    with pytest.raises(OSError, match="simulated disk-full"):
        get_unsubscribe_secret()

    assert not path.exists(), "a failed replace must not leave a half-written secret"
    orphans = list(path.parent.glob(f"{path.name}.*.tmp"))
    assert orphans == [], f"expected no orphaned tmp file, found {orphans}"
