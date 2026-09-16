"""Reading an uploaded archive safely.

Nothing is ever extracted to disk. Member names are matched against an exact allowlist — plus
one narrow generated class, `media/<sha256>` — and only recognised members are opened, so a
crafted name like `../../etc/passwd` is not sanitised — it is simply never a file this code
asks for, and there is no write for it to aim at. Sizes are checked against the zip directory
*and* enforced again while reading, because a zip's declared `file_size` is attacker-controlled
metadata, not a fact.

The archive is read from a `Path`, never held in memory: a family's photographs make an archive
that is hundreds of megabytes, and preview (a diff the Steward looks at before deciding) must
stay cheap. **Media members are never opened here.** Their digests and declared sizes come from
the zip directory alone; `Archive.source` carries the file forward so `importer/apply.py` can
reopen it and stream each blob through `blobs.put_stream`, which is where a media member's real
bytes are counted and checked — exactly what `_read_member` does for the text members below.

There is one whole-file ceiling, `settings.max_upload_bytes`, and it is the same number the
ASGI upload middleware already enforces on these routes — this module re-reads the setting
rather than keeping a second constant that can silently drift from it.
"""

import contextvars
import json
import logging
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

from evertold.attachments import blobs
from evertold.config import get_settings
from evertold.export.manifest import (
    ALL_MEMBERS,
    DATA_MEMBERS,
    FORMAT_VERSION,
    MEDIA_PREFIX,
    MEMBER_JOURNAL_MD,
    MEMBER_MANIFEST,
)

logger = logging.getLogger(__name__)

#: The decompression ceiling for the *text* members. A zip bomb declares a small compressed
#: size and expands without bound, so the read loop stops at this total regardless of what the
#: directory claimed. Media members have their own budget (see `read_archive`) and never pass
#: through this one.
MAX_TOTAL_UNCOMPRESSED_BYTES = 256 * 1024 * 1024
MAX_MEMBER_UNCOMPRESSED_BYTES = 64 * 1024 * 1024
#: A family archive with thousands of photographs is entirely plausible, so the media class
#: needs real room; a directory of a million garbage entries is still rejected below, before a
#: single name is inspected. The 64 is the old ceiling for the eleven text members, kept
#: deliberately loose so a handful of tampered or extra names still falls through to the
#: specific "which name" error rather than dying at the count.
MAX_MEDIA_MEMBERS = 5_000
MAX_MEMBERS = 64 + MAX_MEDIA_MEMBERS

#: Present only in a `format_version == 2` archive. A version-1 archive predates attachments
#: entirely and must still import, so this member is allowed but not required.
MEMBER_ATTACHMENTS = "data/attachments.json"
_OPTIONAL_MEMBERS = frozenset({MEMBER_ATTACHMENTS})

#: Every format version this instance can read. Version 1 has no `data/attachments.json` and no
#: `media/` members; it imports as an archive with no attachments.
_READABLE_FORMAT_VERSIONS: tuple[int, ...] = (1, FORMAT_VERSION)

#: Collections keyed by a composite pair rather than an `id` column — the two join tables.
_COMPOSITE_KEYS: dict[str, tuple[str, ...]] = {
    "data/grants.json": ("journal_id", "person_id"),
    "data/audience_members.json": ("audience_id", "person_id"),
}


class ArchiveError(Exception):
    """An archive this instance will not read. The message is shown to the Steward."""


@dataclass(frozen=True)
class Archive:
    """A validated archive: its text read into memory, its media left on disk.

    Structure is guaranteed; meaning is phase 6's job. `media_digests` and `media_bytes` are
    what the zip *directory* says — no media member has been opened at this point — and
    `source` is the archive file itself, so apply can reopen it and stream those bytes.
    """

    manifest: dict[str, Any]
    journal_md: str
    journal: dict[str, Any]
    people: list[dict[str, Any]]
    grants: list[dict[str, Any]]
    audiences: list[dict[str, Any]]
    audience_members: list[dict[str, Any]]
    life_facts: list[dict[str, Any]]
    entries: list[dict[str, Any]]
    prompts: list[dict[str, Any]]
    entry_shares: list[dict[str, Any]]
    reactions: list[dict[str, Any]]
    #: The archive file on disk. Still open-able for as long as the caller keeps it around —
    #: `importer/apply.py` reopens it to stream media, so callers that spool an upload must
    #: not unlink it until the import is finished.
    source: Path
    attachments: list[dict[str, Any]] = field(default_factory=list)
    media_digests: frozenset[str] = frozenset()
    media_bytes: int = 0

    @property
    def instance_id(self) -> str:
        return self.manifest["instance_id"]

    @property
    def journal_id(self) -> str:
        return self.manifest["journal"]["id"]


def _truncate_name(name: str, limit: int = 80) -> str:
    """Attacker-controlled text heading for a log and a screen — never shown in full."""
    return name if len(name) <= limit else name[:limit]


def _read_member(zf: zipfile.ZipFile, name: str, budget: int) -> bytes:
    """Read one text member, never decompressing more than `budget` bytes.

    `budget` is the remaining total allowance, decremented member by member by the caller.
    Reading `budget + 1` and checking the length is what actually stops a bomb — the
    declared-size check before this loop only checks what the zip directory *claims*.
    """
    with zf.open(name) as handle:
        data = handle.read(budget + 1)
    if len(data) > budget:
        raise ArchiveError("That archive is too big to import.")
    return data


def key_of(member: str, record: dict[str, Any]) -> str:
    """The identity of a record within its collection: `id`, or the composite key for the two
    join tables that have none."""
    fields = _COMPOSITE_KEYS.get(member, ("id",))
    return ":".join(str(record[field]) for field in fields)


def _has_valid_key(member: str, record: dict[str, Any]) -> bool:
    fields = _COMPOSITE_KEYS.get(member, ("id",))
    return all(isinstance(record.get(field), str) and record[field] for field in fields)


def _media_digest(name: str) -> str | None:
    """The digest a `media/` member is named for, or `None` if this is not one.

    The hex check is the whole point: `media/../../x` starts with the prefix too, and the part
    after it is later used as a blob name.
    """
    if not name.startswith(MEDIA_PREFIX):
        return None
    digest = name[len(MEDIA_PREFIX) :]
    return digest if blobs.is_valid_digest(digest) else None


def read_archive(source: Path) -> Archive:
    """Validate the archive at `source` end to end and return the records it contains.

    Checks run in a fixed order — archive size, member count, member names, declared sizes,
    format version, then per-member JSON shape — so the first failure reported is always the
    most understandable one. Every failure raises `ArchiveError` with copy a Steward can act
    on. Nothing is written anywhere, on success or failure, and no `media/` member is opened.
    """
    settings = get_settings()
    max_archive_bytes = settings.max_upload_bytes
    # The per-file ceiling an upload of that same photo would have had to pass.
    max_media_member_bytes = settings.max_attachment_bytes
    # Media is bounded by the whole-archive ceiling rather than a third number of its own.
    max_media_total_bytes = settings.max_upload_bytes

    if source.stat().st_size > max_archive_bytes:
        limit_mb = max_archive_bytes // (1024 * 1024)
        raise ArchiveError(f"That file is too big to import (the limit is {limit_mb} MB).")

    try:
        zf = zipfile.ZipFile(source)
    except (zipfile.BadZipFile, zipfile.LargeZipFile):
        raise ArchiveError(
            "That doesn't look like an Evertold archive — it isn't a zip file."
        ) from None

    with zf:
        infolist = zf.infolist()
        if len(infolist) > MAX_MEMBERS:
            raise ArchiveError("That archive has more files in it than an Evertold archive should.")

        expected = set(ALL_MEMBERS)
        present: set[str] = set()
        unexpected: list[str] = []
        media_sizes: dict[str, int] = {}
        for info in infolist:
            name = info.filename
            if name in expected:
                present.add(name)
                continue
            digest = _media_digest(name)
            if digest is None:
                unexpected.append(name)
                continue
            media_sizes[digest] = info.file_size

        missing = sorted((expected - _OPTIONAL_MEMBERS) - present)
        if missing:
            raise ArchiveError(f"That archive is missing {missing[0]}.")
        if unexpected:
            name = _truncate_name(sorted(unexpected)[0])
            raise ArchiveError(f"That archive contains a file we don't recognise: {name!r}.")

        total_declared = 0
        for info in infolist:
            if info.filename not in expected:
                continue
            if info.file_size > MAX_MEMBER_UNCOMPRESSED_BYTES:
                raise ArchiveError("That archive is too big to import.")
            total_declared += info.file_size
        if total_declared > MAX_TOTAL_UNCOMPRESSED_BYTES:
            raise ArchiveError("That archive is too big to import.")

        # Media is judged on the directory's word alone — nothing here opens one. The bytes
        # are counted for real in `apply`, where each member is streamed into the blob store
        # under the same ceiling.
        media_bytes = 0
        for size in media_sizes.values():
            if size > max_media_member_bytes:
                raise ArchiveError("One of the photos or recordings in that archive is too big.")
            media_bytes += size
        if media_bytes > max_media_total_bytes:
            raise ArchiveError("That archive is too big to import.")

        budget = MAX_TOTAL_UNCOMPRESSED_BYTES
        raw: dict[str, bytes] = {}
        for name in ALL_MEMBERS:
            if name not in present:
                continue
            data = _read_member(zf, name, budget)
            raw[name] = data
            budget -= len(data)

    try:
        manifest = json.loads(raw[MEMBER_MANIFEST])
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise ArchiveError("That archive's manifest.json is damaged.") from None
    if not isinstance(manifest, dict):
        raise ArchiveError("That archive's manifest.json is damaged.")

    version = manifest.get("format_version")
    if (
        not isinstance(version, int)
        or isinstance(version, bool)
        or version not in _READABLE_FORMAT_VERSIONS
    ):
        readable = ", ".join(str(value) for value in _READABLE_FORMAT_VERSIONS)
        raise ArchiveError(
            f"That archive was made by a different version of Evertold "
            f"(format {version}, this instance reads {readable})."
        )

    manifest_journal = manifest.get("journal")
    instance_id = manifest.get("instance_id")
    journal_id = manifest_journal.get("id") if isinstance(manifest_journal, dict) else None
    if (
        not isinstance(instance_id, str)
        or not instance_id
        or not isinstance(journal_id, str)
        or not journal_id
    ):
        raise ArchiveError("That archive doesn't say which journal it came from.")

    try:
        journal_md = raw[MEMBER_JOURNAL_MD].decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        raise ArchiveError("That archive's journal.md isn't readable text.") from None

    parsed: dict[str, Any] = {}
    for name in DATA_MEMBERS:
        if name not in raw:
            # Only an optional member can be absent here; a missing required one was rejected
            # above. A version-1 archive simply has no attachments.
            parsed[name] = []
            continue
        try:
            value = json.loads(raw[name])
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise ArchiveError(f"That archive's {name} is damaged.") from None
        if name == "data/journal.json":
            if not isinstance(value, dict):
                raise ArchiveError(f"That archive's {name} is damaged.")
        else:
            if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
                raise ArchiveError(f"That archive's {name} is damaged.")
            for item in value:
                if not _has_valid_key(name, item):
                    raise ArchiveError(f"That archive's {name} is damaged.")
        parsed[name] = value

    return Archive(
        manifest=manifest,
        journal_md=journal_md,
        journal=parsed["data/journal.json"],
        people=parsed["data/people.json"],
        grants=parsed["data/grants.json"],
        audiences=parsed["data/audiences.json"],
        audience_members=parsed["data/audience_members.json"],
        life_facts=parsed["data/life_facts.json"],
        entries=parsed["data/entries.json"],
        prompts=parsed["data/prompts.json"],
        entry_shares=parsed["data/entry_shares.json"],
        reactions=parsed["data/reactions.json"],
        source=source,
        attachments=parsed[MEMBER_ATTACHMENTS],
        media_digests=frozenset(media_sizes),
        media_bytes=media_bytes,
    )


#: Set only inside `reclaim_archive_files()`. `None` (the default, and always the case outside
#: tests) means "nobody's watching" — `read_archive_bytes` leaves its spool on disk exactly as
#: documented below, and the caller owns it.
_open_archive_files: contextvars.ContextVar[list[Path] | None] = contextvars.ContextVar(
    "_open_archive_files", default=None
)


def read_archive_bytes(payload: bytes) -> Archive:
    """`read_archive` for a caller that already holds the whole payload (mainly tests).

    The spool is deliberately left on disk: the returned `Archive.source` points at it and
    apply streams media out of it later, so unlinking here would leave that field dangling.
    `export/service.py::_write_scoped_archive` leaves its temp file for the caller in the same
    way. A caller wrapped in `reclaim_archive_files()` gets that file back at block exit instead
    of owning it forever — the test suite calls this dozens of times per run and none of those
    call sites were ever going to unlink it themselves.
    """
    with NamedTemporaryFile(prefix="evertold-import-", suffix=".zip", delete=False) as handle:
        handle.write(payload)
        path = Path(handle.name)
    open_files = _open_archive_files.get()
    if open_files is not None:
        open_files.append(path)
    return read_archive(path)


@contextmanager
def reclaim_archive_files() -> Iterator[list[Path]]:
    """Unlink every temp file `read_archive_bytes` creates for the duration of this block.

    For test suites that call `read_archive_bytes` freely and would otherwise never revisit
    the returned `Archive.source` to unlink it (see that function's docstring). Registration
    happens before `read_archive` runs, so a spool is reclaimed even when the payload is
    invalid and `read_archive` raises. Yields the live registration list, so a caller — chiefly
    the regression test for this function — can inspect what has been created so far without
    reaching into module-private state.
    """
    open_files: list[Path] = []
    token = _open_archive_files.set(open_files)
    try:
        yield open_files
    finally:
        _open_archive_files.reset(token)
        for path in open_files:
            path.unlink(missing_ok=True)
        for path in open_files or []:
            path.unlink(missing_ok=True)
