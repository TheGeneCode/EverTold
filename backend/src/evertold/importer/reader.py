"""Reading an uploaded archive safely.

Nothing is ever extracted to disk. Member names are matched against an exact allowlist and
only recognised members are opened, so a crafted name like `../../etc/passwd` is not
sanitised — it is simply never a file this code asks for, and there is no write for it to
aim at. Sizes are checked against the zip directory *and* enforced again while reading, because
a zip's declared `file_size` is attacker-controlled metadata, not a fact.
"""

import io
import json
import logging
import zipfile
from dataclasses import dataclass
from typing import Any

from evertold.export.manifest import (
    ALL_MEMBERS,
    DATA_MEMBERS,
    FORMAT_VERSION,
    MEMBER_JOURNAL_MD,
    MEMBER_MANIFEST,
)

logger = logging.getLogger(__name__)

#: A whole-journal archive at family scale is well under a megabyte of plain text. 64 MB is
#: room for an implausibly prolific lifetime and still small enough to hold while checking.
MAX_ARCHIVE_BYTES = 64 * 1024 * 1024
#: The decompression ceiling. A zip bomb declares a small compressed size and expands without
#: bound, so the read loop stops at this total regardless of what the directory claimed.
MAX_TOTAL_UNCOMPRESSED_BYTES = 256 * 1024 * 1024
MAX_MEMBER_UNCOMPRESSED_BYTES = 64 * 1024 * 1024
#: The format has exactly eleven members, but this ceiling is deliberately looser: a handful
#: of tampered or extra names should still fall through to the specific "which name" error
#: below, while a directory of a million garbage entries is rejected here, before opening any
#: of them, without even inspecting a single name.
MAX_MEMBERS = 64

#: Collections keyed by a composite pair rather than an `id` column — the two join tables.
_COMPOSITE_KEYS: dict[str, tuple[str, ...]] = {
    "data/grants.json": ("journal_id", "person_id"),
    "data/audience_members.json": ("audience_id", "person_id"),
}


class ArchiveError(Exception):
    """An archive this instance will not read. The message is shown to the Steward."""


@dataclass(frozen=True)
class Archive:
    """A validated archive, in memory. Structure is guaranteed; meaning is phase 6's job."""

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
    """Read one member, never decompressing more than `budget` bytes.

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


def read_archive(payload: bytes) -> Archive:
    """Validate `payload` end to end and return the records it contains.

    Checks run in a fixed order — archive size, member count, member names, declared sizes,
    format version, then per-member JSON shape — so the first failure reported is always the
    most understandable one. Every failure raises `ArchiveError` with copy a Steward can act
    on. Nothing is written anywhere, on success or failure.
    """
    if len(payload) > MAX_ARCHIVE_BYTES:
        raise ArchiveError("That file is too big to import (the limit is 64 MB).")

    try:
        zf = zipfile.ZipFile(io.BytesIO(payload))
    except (zipfile.BadZipFile, zipfile.LargeZipFile):
        raise ArchiveError(
            "That doesn't look like an Evertold archive — it isn't a zip file."
        ) from None

    with zf:
        infolist = zf.infolist()
        if len(infolist) > MAX_MEMBERS:
            raise ArchiveError("That archive has more files in it than an Evertold archive should.")

        present = {info.filename for info in infolist}
        expected = set(ALL_MEMBERS)
        if present != expected:
            missing = sorted(expected - present)
            if missing:
                raise ArchiveError(f"That archive is missing {missing[0]}.")
            unexpected = sorted(present - expected)
            name = _truncate_name(unexpected[0])
            raise ArchiveError(f"That archive contains a file we don't recognise: {name!r}.")

        total_declared = 0
        for info in infolist:
            if info.file_size > MAX_MEMBER_UNCOMPRESSED_BYTES:
                raise ArchiveError("That archive is too big to import.")
            total_declared += info.file_size
        if total_declared > MAX_TOTAL_UNCOMPRESSED_BYTES:
            raise ArchiveError("That archive is too big to import.")

        budget = MAX_TOTAL_UNCOMPRESSED_BYTES
        raw: dict[str, bytes] = {}
        for name in ALL_MEMBERS:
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
    if version != FORMAT_VERSION:
        raise ArchiveError(
            f"That archive was made by a different version of Evertold "
            f"(format {version}, this instance reads {FORMAT_VERSION})."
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
    )
