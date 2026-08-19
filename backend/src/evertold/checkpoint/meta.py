"""What a checkpoint says about itself.

The metadata describes the snapshot it ships beside, not the live database — every field is
read from `db.sqlite` after the copy is taken, so a checkpoint that is later moved to another
machine still reports what is actually in it.
"""

import hashlib
import json
import sqlite3
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

META_FILENAME = "meta.json"
DB_FILENAME = "db.sqlite"
FORMAT_VERSION = 1

_COUNTED_TABLES = (
    "person",
    "journal",
    "entry",
    "prompt",
    "life_fact",
    "audience",
    "grant",
    "reaction",
    "device_session",
)


class CheckpointError(RuntimeError): ...


class CheckpointCorruptError(CheckpointError): ...


@dataclass(frozen=True)
class CheckpointMeta:
    name: str
    created_at: datetime  # aware UTC
    schema_revision: str | None  # None = the snapshot was never migrated
    sha256: str  # of db.sqlite
    db_bytes: int
    counts: dict[str, int]
    note: str | None = None
    source_host: str | None = None
    git_commit: str | None = None
    format_version: int = FORMAT_VERSION


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def to_json(meta: CheckpointMeta) -> str:
    data = asdict(meta)
    data["created_at"] = meta.created_at.isoformat()
    return json.dumps(data, indent=2, sort_keys=True) + "\n"


def write_meta(directory: Path, meta: CheckpointMeta) -> Path:
    path = directory / META_FILENAME
    path.write_text(to_json(meta), encoding="utf-8")
    return path


def read_meta(directory: Path) -> CheckpointMeta:
    path = directory / META_FILENAME
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise CheckpointCorruptError(f"Malformed checkpoint metadata: {path}") from exc

    try:
        format_version = data["format_version"]
        created_at_raw = data["created_at"]
        name = data["name"]
        schema_revision = data["schema_revision"]
        sha256 = data["sha256"]
        db_bytes = data["db_bytes"]
        counts = data["counts"]
        note = data.get("note")
        source_host = data.get("source_host")
        git_commit = data.get("git_commit")
    except KeyError as exc:
        raise CheckpointCorruptError(f"Checkpoint metadata missing key {exc}: {path}") from exc

    try:
        if format_version > FORMAT_VERSION:
            raise CheckpointCorruptError(
                f"Checkpoint metadata format_version {format_version} is newer than "
                f"this build supports ({FORMAT_VERSION}): {path}"
            )
    except TypeError as exc:
        # e.g. format_version is a string or None -- a bad comparison, not a bad JSON parse,
        # but still corrupt metadata and not something callers like list_checkpoints() should
        # see as an unhandled crash.
        raise CheckpointCorruptError(
            f"Checkpoint metadata format_version {format_version!r} is not a number: {path}"
        ) from exc

    try:
        created_at = datetime.fromisoformat(created_at_raw)
    except (TypeError, ValueError) as exc:
        raise CheckpointCorruptError(
            f"Checkpoint metadata has an unparsable created_at {created_at_raw!r}: {path}"
        ) from exc
    if created_at.tzinfo is None:
        created_at = created_at.replace(tzinfo=UTC)

    return CheckpointMeta(
        name=name,
        created_at=created_at,
        schema_revision=schema_revision,
        sha256=sha256,
        db_bytes=db_bytes,
        counts=counts,
        note=note,
        source_host=source_host,
        git_commit=git_commit,
        format_version=format_version,
    )


def count_rows(db_path: Path) -> dict[str, int]:
    connection = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        counts: dict[str, int] = {}
        for table in _COUNTED_TABLES:
            try:
                cursor = connection.execute(f'SELECT count(*) FROM "{table}"')
                counts[table] = cursor.fetchone()[0]
            except sqlite3.DatabaseError:
                counts[table] = -1
        return counts
    finally:
        connection.close()
