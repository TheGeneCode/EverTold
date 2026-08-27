"""Pure filesystem tests of evertold.attachments.blobs."""

import concurrent.futures
import hashlib
import threading
from pathlib import Path

import pytest

from evertold.attachments.blobs import (
    BlobError,
    BlobMissingError,
    BlobTooLargeError,
    blob_path,
    copy_into,
    exists,
    is_valid_digest,
    iter_digests,
    put_bytes,
    put_stream,
    resolve,
    verify,
)


def test_put_stream_lands_at_sharded_path(tmp_path: Path) -> None:
    """put_bytes lands at the correct sharded path with correct metadata."""
    root = tmp_path / "store"
    result = put_bytes(root, b"hello", max_bytes=1024)

    expected_sha = hashlib.sha256(b"hello").hexdigest()
    assert result.sha256 == expected_sha
    assert result.size_bytes == 5
    assert result.created is True

    # Verify file exists at sharded path
    final_path = root / expected_sha[:2] / expected_sha[2:4] / expected_sha
    assert final_path.is_file()
    assert final_path.read_bytes() == b"hello"


def test_put_stream_dedupes_identical_content(tmp_path: Path) -> None:
    """Second call with identical content returns created=False and leaves one file."""
    root = tmp_path / "store"

    first = put_bytes(root, b"hello", max_bytes=1024)
    second = put_bytes(root, b"hello", max_bytes=1024)

    assert second.sha256 == first.sha256
    assert second.created is False
    assert list(iter_digests(root)) == [first.sha256]


def test_put_stream_rejects_over_budget_and_leaves_no_spool(tmp_path: Path) -> None:
    """Oversized content raises BlobTooLargeError and cleans spool."""
    root = tmp_path / "store"

    with pytest.raises(BlobTooLargeError):
        put_stream(root, [b"x" * 100], max_bytes=50)

    assert list((root / "incoming").iterdir()) == []


def test_put_stream_rejects_empty(tmp_path: Path) -> None:
    """Empty content raises BlobError and leaves no file."""
    root = tmp_path / "store"

    with pytest.raises(BlobError):
        put_bytes(root, b"", max_bytes=1024)

    # incoming directory may be created but should be empty
    incoming = root / "incoming"
    if incoming.exists():
        assert list(incoming.iterdir()) == []


def test_put_stream_cleans_spool_when_source_raises(tmp_path: Path) -> None:
    """When the generator raises, propagate and clean spool."""
    root = tmp_path / "store"

    def failing_generator():  # type: ignore[no-untyped-def]
        yield b"chunk"
        raise RuntimeError("Simulated failure")

    with pytest.raises(RuntimeError):
        put_stream(root, failing_generator(), max_bytes=1024)

    assert list((root / "incoming").iterdir()) == []


def test_blob_path_rejects_traversal(tmp_path: Path) -> None:
    """blob_path rejects path traversal attempts."""
    root = tmp_path / "store"

    with pytest.raises(BlobError):
        blob_path(root, "../../etc/passwd")


def test_blob_path_rejects_uppercase(tmp_path: Path) -> None:
    """blob_path rejects uppercase (not lowercase hex)."""
    root = tmp_path / "store"

    with pytest.raises(BlobError):
        blob_path(root, "A" * 64)


def test_blob_path_rejects_short_digest(tmp_path: Path) -> None:
    """blob_path rejects digests that aren't exactly 64 hex chars."""
    root = tmp_path / "store"

    with pytest.raises(BlobError):
        blob_path(root, "abc")


def test_verify_detects_corruption(tmp_path: Path) -> None:
    """verify returns False for corrupted file, True for intact."""
    root = tmp_path / "store"

    result = put_bytes(root, b"original", max_bytes=1024)
    assert verify(root, result.sha256) is True

    # Corrupt the file
    final_path = resolve(root, result.sha256)
    final_path.write_bytes(b"corrupted")

    assert verify(root, result.sha256) is False


def test_resolve_missing_blob(tmp_path: Path) -> None:
    """resolve raises BlobMissingError for nonexistent blob."""
    root = tmp_path / "store"

    with pytest.raises(BlobMissingError):
        resolve(root, "b" * 64)


def test_iter_digests_skips_incoming_and_strays(tmp_path: Path) -> None:
    """iter_digests returns only valid digests, skipping incoming/ and misnamed files."""
    root = tmp_path / "store"

    # Store one valid blob
    valid = put_bytes(root, b"data", max_bytes=1024)

    # Create incoming spool file
    (root / "incoming").mkdir(parents=True, exist_ok=True)
    (root / "incoming" / "blob.x.tmp").write_bytes(b"junk")

    # Create misnamed file
    (root / "ab" / "cd").mkdir(parents=True, exist_ok=True)
    (root / "ab" / "cd" / "not-a-hash").write_bytes(b"junk")

    result = list(iter_digests(root))
    assert result == [valid.sha256]


def test_iter_digests_missing_root_yields_nothing(tmp_path: Path) -> None:
    """A root that was never created (e.g. before the first upload) is not an error."""
    root = tmp_path / "never-created"

    assert list(iter_digests(root)) == []


def test_exists_rejects_invalid_digest_without_raising(tmp_path: Path) -> None:
    """`exists` short-circuits on an invalid digest instead of raising like `blob_path`."""
    root = tmp_path / "store"

    assert exists(root, "not-a-hash") is False
    assert exists(root, "a" * 63) is False
    assert exists(root, "b" * 64) is False  # valid shape, nothing stored there


def test_copy_into_missing_blob_raises(tmp_path: Path) -> None:
    """`copy_into` surfaces `BlobMissingError` via `resolve` rather than writing a partial
    or empty file at the target."""
    root = tmp_path / "store"
    target = tmp_path / "out.bin"

    with pytest.raises(BlobMissingError):
        copy_into(root, "c" * 64, target)

    assert not target.exists()


@pytest.mark.parametrize(
    ("digest", "expected"),
    [
        ("a" * 63, False),  # just below min length
        ("a" * 64, True),  # at min/max (fixed-width) -- valid
        ("a" * 65, False),  # just above max length
        ("", False),  # empty
        ("A" * 64, False),  # uppercase hex is not accepted
        ("g" * 64, False),  # not a hex character
        ("a" * 64 + "\n", False),  # trailing newline: \Z (not $) must reject this
        ("a" * 32 + "\n" + "a" * 31, False),  # embedded newline mid-string
        ("../" + "a" * 61, False),  # path traversal shape
    ],
)
def test_is_valid_digest_boundaries(digest: str, expected: bool) -> None:
    """Pins the `\\A[0-9a-f]{64}\\Z` boundary, including the `\\Z`-vs-`$` trailing-newline
    trap called out as a risk area: `$` (without MULTILINE) would accept a 64-hex-char
    string immediately followed by a single trailing newline; `\\Z` correctly does not."""
    assert is_valid_digest(digest) is expected


def test_put_stream_accepts_exactly_max_bytes(tmp_path: Path) -> None:
    """The boundary is `> max_bytes`, so a stream of exactly `max_bytes` must succeed."""
    root = tmp_path / "store"
    payload = b"x" * 50

    result = put_bytes(root, payload, max_bytes=50)

    assert result.size_bytes == 50
    assert result.created is True


def test_put_stream_rejects_one_byte_over_max_crossing_a_chunk_boundary(tmp_path: Path) -> None:
    """The overage is detected mid-stream (on the chunk that tips the running total past the
    limit), not just when a single oversized chunk arrives -- and that final chunk must never
    be written or hashed."""
    root = tmp_path / "store"

    with pytest.raises(BlobTooLargeError):
        put_stream(root, [b"x" * 25, b"x" * 26], max_bytes=50)

    assert list((root / "incoming").iterdir()) == []


def test_put_stream_replace_oserror_dedupes_when_a_concurrent_writer_won(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Simulates losing a race to a concurrent writer of identical content: `tmp.replace`
    fails (as it does on Windows over an open file, or under a genuine rename race), but by
    the time the `except OSError` handler checks, the other writer's identical bytes are
    already at `final`. Must dedupe cleanly rather than propagate the OSError."""
    root = tmp_path / "store"
    payload = b"raced content"

    def fake_replace(self: Path, target: Path) -> None:
        # Stand-in for "another writer's rename already landed identical bytes here."
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(self.read_bytes())
        raise OSError("simulated: can't replace, concurrent writer already there")

    monkeypatch.setattr(Path, "replace", fake_replace)

    result = put_bytes(root, payload, max_bytes=1024)

    assert result.created is False
    assert result.sha256 == hashlib.sha256(payload).hexdigest()
    final_path = blob_path(root, result.sha256)
    assert final_path.is_file()
    assert final_path.read_bytes() == payload
    assert list((root / "incoming").iterdir()) == []


def test_put_stream_replace_oserror_propagates_when_no_winner_appears(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A `tmp.replace` failure with no concurrent winner at `final` is a real error, not a
    race to lose gracefully -- it must propagate and still clean the spool."""
    root = tmp_path / "store"

    def fake_replace(self: Path, target: Path) -> None:
        raise OSError("simulated failure, nobody else wrote this blob")

    monkeypatch.setattr(Path, "replace", fake_replace)

    with pytest.raises(OSError, match="simulated failure"):
        put_bytes(root, b"content", max_bytes=1024)

    assert list((root / "incoming").iterdir()) == []


def test_put_stream_concurrent_identical_writes_dedupe_exactly_once(tmp_path: Path) -> None:
    """True concurrent writers (not mocked) racing to store the same bytes.

    BUG PIN, not a correctness assertion: `tmp.replace(final)` is `os.replace`/rename(2),
    which is atomic but does NOT raise when the target already exists -- every racer's
    replace silently "succeeds", so the `except OSError` dedupe-race branch in `put_stream`
    is unreachable for this exact scenario (it only helps the literal Windows
    open-file-handle case). Observed on this machine: repeated runs return `created=True`
    from more than one worker (nondeterministically, e.g. 1/8, 3/8), so `created` is NOT a
    reliable "I am the sole writer" signal under concurrency -- any future caller-side logic
    that gates a once-only side effect (a dedupe metric, a post-processing trigger) on
    `created=True` would be unsafe. What genuinely does hold, and is asserted here: content
    integrity survives the race (single correct file on disk, matching every worker's
    reported digest), no exception escapes any worker, and the spool is left clean.
    """
    root = tmp_path / "store"
    payload = b"concurrent payload" * 4096  # large enough that writes overlap in time
    worker_count = 8
    barrier = threading.Barrier(worker_count)

    def worker() -> object:
        barrier.wait()
        return put_bytes(root, payload, max_bytes=10_000_000)

    with concurrent.futures.ThreadPoolExecutor(max_workers=worker_count) as pool:
        results = list(pool.map(lambda _: worker(), range(worker_count)))

    # At least one worker must report created=True -- the blob must actually get created.
    # NOT asserted: exactly one. See the bug note above.
    assert any(r.created for r in results)
    assert {r.sha256 for r in results} == {hashlib.sha256(payload).hexdigest()}
    final_path = blob_path(root, results[0].sha256)
    assert final_path.read_bytes() == payload
    assert list((root / "incoming").iterdir()) == []
