"""The content-addressed blob store: files named by the sha256 of their own contents.

Immutability is the whole design. A blob's name IS its hash, so it can never change under a
row that points at it, it never needs renaming when an entry is trashed or restored or
conflict-copied, and the same photo attached to two entries is stored once.

**No function here ever deletes a blob**, and none should ever be added. v1 has no hard
deletes (CLAUDE.md, "memories are sacred"); `jobs/purge.py` may one day delete attachment
*rows* so an expired entry can go, and the files it orphans stay on disk on purpose. The only
thing this module ever unlinks is its own temp spool.

`incoming/` holds partial writes. It sits inside the store rather than in the system temp
directory so the final move is a same-volume rename — atomic — exactly as
`checkpoint_dir` is placed beside the database for the same reason.
"""

import hashlib
import logging
import re
import shutil
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile

logger = logging.getLogger(__name__)

#: Lowercase hex, exactly 64 characters. A value that does not match is never turned into a
#: path — traversal is not sanitised here, it is unrepresentable, the same posture
#: `importer/reader.py` takes with archive member names.
_SHA256_RE = re.compile(r"\A[0-9a-f]{64}\Z")

INCOMING_DIRNAME = "incoming"

#: Chunk size for hashing and copying. 64 KiB is the usual sweet spot for a NAS spindle and
#: keeps peak memory per concurrent upload trivial.
CHUNK_BYTES = 64 * 1024


class BlobError(Exception):
    """Something is wrong with a blob or the name given for one."""


class BlobTooLargeError(BlobError):
    """The stream exceeded the byte budget it was given."""


class BlobMissingError(BlobError):
    """A blob this instance has a row for is not on disk.

    Almost always means a database-only restore: Litestream replicates the SQLite file and
    nothing else, so a Litestream restore brings back every row and no file. See
    docs/ops/BACKUPS.md and `attachments/integrity.py`.
    """


@dataclass(frozen=True)
class BlobRef:
    """A stored blob: what it is called and how big it is."""

    sha256: str
    size_bytes: int
    #: False when an identical blob was already present, so the caller can log a dedupe.
    #: Best-effort, not a strict "exactly one writer sees True" guarantee: `Path.replace`
    #: does not raise when two callers race to write the same never-before-seen content —
    #: it silently overwrites — so both can observe `created=True`. Harmless (the bytes are
    #: identical by definition, so whichever write "wins" is correct); do not gate a
    #: once-only side effect on this flag.
    created: bool


def is_valid_digest(sha256: str) -> bool:
    return bool(_SHA256_RE.match(sha256))


def blob_path(root: Path, sha256: str) -> Path:
    """Where a blob with this digest lives: `root/ab/cd/abcd…`.

    Two levels of two hex characters: 65,536 leaf directories, so even an implausibly
    prolific family keeps every directory listing small on a NAS filesystem.
    """
    if not is_valid_digest(sha256):
        raise BlobError("That is not a valid content hash.")
    return root / sha256[:2] / sha256[2:4] / sha256


def put_stream(root: Path, chunks: Iterable[bytes], *, max_bytes: int) -> BlobRef:
    """Hash `chunks` into the store, returning where they landed.

    The stream is written to a unique temp file under `incoming/` while being hashed, then
    moved into place. Nothing is buffered in memory beyond one chunk, so a 32 MiB upload
    costs 64 KiB of RAM rather than 32 MiB — which is what keeps several concurrent uploads
    inside the container's 1 GB limit.

    `max_bytes` is enforced while reading, not from a declared length: a declared size is
    metadata a caller controls, and the middleware ceiling it has already passed is a
    different (looser) number.
    """
    incoming = root / INCOMING_DIRNAME
    incoming.mkdir(parents=True, exist_ok=True)

    digest = hashlib.sha256()
    size = 0
    with NamedTemporaryFile(dir=incoming, prefix="blob.", suffix=".tmp", delete=False) as handle:
        tmp = Path(handle.name)
        try:
            for chunk in chunks:
                size += len(chunk)
                if size > max_bytes:
                    raise BlobTooLargeError("That file is too big for us to take.")
                digest.update(chunk)
                handle.write(chunk)
        except BaseException:
            handle.close()
            tmp.unlink(missing_ok=True)
            raise

    if size == 0:
        tmp.unlink(missing_ok=True)
        raise BlobError("That file is empty.")

    sha256 = digest.hexdigest()
    final = blob_path(root, sha256)
    final.parent.mkdir(parents=True, exist_ok=True)

    if final.exists():
        # Dedupe: the bytes are already here, by definition identical. Drop the spool and
        # keep the existing file — never replace it, because another request may have it
        # open for reading and Windows refuses a replace over an open file.
        tmp.unlink(missing_ok=True)
        return BlobRef(sha256=sha256, size_bytes=size, created=False)

    try:
        tmp.replace(final)
    except OSError:
        # Windows-only in practice: MoveFileEx refuses to replace a file another process
        # still has open (e.g. `verify()` mid-read). On POSIX, and on Windows when nobody
        # holds the file open, a race with a concurrent writer of the same content resolves
        # silently — the replace just succeeds — so this branch does not catch that case;
        # see BlobRef.created's docstring. Identical bytes either way, so whoever's replace
        # lands is correct; drop the spool rather than fight for it.
        if final.exists():
            tmp.unlink(missing_ok=True)
            return BlobRef(sha256=sha256, size_bytes=size, created=False)
        tmp.unlink(missing_ok=True)
        raise

    return BlobRef(sha256=sha256, size_bytes=size, created=True)


def put_bytes(root: Path, payload: bytes, *, max_bytes: int) -> BlobRef:
    """`put_stream` for a caller that already holds the whole value (tests, small imports)."""
    return put_stream(root, [payload], max_bytes=max_bytes)


def resolve(root: Path, sha256: str) -> Path:
    """The path of an existing blob, or `BlobMissingError`."""
    path = blob_path(root, sha256)
    if not path.is_file():
        raise BlobMissingError("We couldn't find the file for that attachment.")
    return path


def exists(root: Path, sha256: str) -> bool:
    return is_valid_digest(sha256) and blob_path(root, sha256).is_file()


def verify(root: Path, sha256: str) -> bool:
    """Re-hash a stored blob and compare. The integrity report's workhorse."""
    try:
        path = resolve(root, sha256)
    except BlobMissingError:
        return False
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(CHUNK_BYTES), b""):
            digest.update(chunk)
    return digest.hexdigest() == sha256


def iter_digests(root: Path) -> Iterator[str]:
    """Every blob in the store, by digest. Skips `incoming/` and anything misnamed."""
    if not root.is_dir():
        return
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        if INCOMING_DIRNAME in path.parts:
            continue
        if is_valid_digest(path.name):
            yield path.name


def copy_into(root: Path, sha256: str, target: Path) -> None:
    """Copy a stored blob out to `target` (the export writer's escape hatch)."""
    shutil.copyfile(resolve(root, sha256), target)
