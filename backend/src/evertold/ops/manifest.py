"""What a restored database must contain, and whether it does.

Written before a backup is taken and verified after a restore. Three layers, because each
catches something the others miss:

- Row counts per table: catches a whole table that did not come back.
- A digest over every entry's (id, rev, sha256(body)): catches any content drift anywhere,
  but says nothing about where.
- A random sample of entries with individual hashes: says exactly which memory survived,
  which is the part a human can actually believe.

The digest is over a SORTED, explicitly-encoded sequence. Row order from SQLite is not
guaranteed across a restore, and a digest that depends on it would fail on a perfectly good
backup — which is worse than useless, because it trains you to ignore the drill.
"""

import argparse
import hashlib
import json
import logging
import random
import sys
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

import sqlalchemy as sa
from sqlalchemy.orm import Session

from evertold.models import Entry
from evertold.models.base import Base

logger = logging.getLogger(__name__)

#: How many entries get an individual hash recorded. Enough to be convincing, small enough
#: that the manifest stays readable by eye.
DEFAULT_SAMPLE_SIZE = 25

MANIFEST_VERSION = 1


@dataclass(frozen=True)
class EntrySample:
    id: str
    rev: int
    digest: str


@dataclass(frozen=True)
class Manifest:
    version: int
    created_at: str
    instance_id: str
    row_counts: dict[str, int]
    entry_digest: str
    sample: list[EntrySample]


def _entry_row_digest(entry_id: str, rev: int, title: str | None, body: str | None) -> str:
    """One entry's content hash.

    Each field is length-prefixed rather than joined with a separator: `id`/`rev` can never
    contain a separator character, but `title`/`body` are free text a Journaler can type
    anything into, including one — a separator alone would let ("x\\x1fy", "z") and
    ("x", "y\\x1fz") hash identically, the classic shifted-field bug the separator was meant
    to prevent. Prefixing every field with its own byte length removes the ambiguity
    regardless of what the field contains.
    """
    fields = [entry_id, str(rev), title or "", body or ""]
    payload = "".join(f"{len(f.encode('utf-8'))}:{f}" for f in fields)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def build_manifest(
    session: Session, *, sample_size: int = DEFAULT_SAMPLE_SIZE, seed: int = 0
) -> Manifest:
    """Snapshot what this database contains. `seed` makes the sample reproducible."""
    from evertold.instance import get_instance_id

    row_counts = {
        table.name: session.execute(sa.select(sa.func.count()).select_from(table)).scalar_one()
        for table in Base.metadata.sorted_tables
    }

    rows = session.execute(
        sa.select(Entry.id, Entry.rev, Entry.title, Entry.body).order_by(Entry.id)
    ).all()
    digests = [_entry_row_digest(r.id, r.rev, r.title, r.body) for r in rows]
    entry_digest = hashlib.sha256("\n".join(digests).encode("utf-8")).hexdigest()

    rng = random.Random(seed)
    chosen = rng.sample(range(len(rows)), min(sample_size, len(rows)))
    sample = [
        EntrySample(id=rows[i].id, rev=rows[i].rev, digest=digests[i]) for i in sorted(chosen)
    ]

    return Manifest(
        version=MANIFEST_VERSION,
        created_at=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        instance_id=get_instance_id(),
        row_counts=row_counts,
        entry_digest=entry_digest,
        sample=sample,
    )


@dataclass(frozen=True)
class Failure:
    check: str
    expected: str
    actual: str


def verify(
    session: Session, manifest: Manifest, *, sample_size: int = DEFAULT_SAMPLE_SIZE
) -> list[Failure]:
    """Compare a restored database against a manifest. Empty list means PASS.

    Every check runs even after one fails: 'the whole prompt table is missing AND three
    entries differ' is a materially different diagnosis from either alone.
    """
    failures: list[Failure] = []

    current = build_manifest(session, sample_size=sample_size)

    for table, expected in manifest.row_counts.items():
        actual = current.row_counts.get(table)
        if actual is None:
            failures.append(Failure(f"table:{table}", str(expected), "table missing"))
        elif actual != expected:
            failures.append(Failure(f"rows:{table}", str(expected), str(actual)))

    for table in current.row_counts:
        if table not in manifest.row_counts:
            failures.append(Failure(f"table:{table}", "absent", "unexpected table"))

    if current.entry_digest != manifest.entry_digest:
        failures.append(Failure("entry_digest", manifest.entry_digest, current.entry_digest))

    by_id = {s.id: s for s in current.sample}
    for expected_sample in manifest.sample:
        # The sample is looked up by id rather than by position: a restore that dropped one
        # early entry would shift every position and report 25 failures for one fault.
        found = by_id.get(expected_sample.id)
        if found is None:
            row = session.execute(
                sa.select(Entry.id, Entry.rev, Entry.title, Entry.body).where(
                    Entry.id == expected_sample.id
                )
            ).first()
            if row is None:
                failures.append(Failure(f"entry:{expected_sample.id}", "present", "missing"))
                continue
            found = EntrySample(
                id=row.id,
                rev=row.rev,
                digest=_entry_row_digest(row.id, row.rev, row.title, row.body),
            )
        if found.digest != expected_sample.digest:
            failures.append(
                Failure(f"entry:{expected_sample.id}", expected_sample.digest, found.digest)
            )

    return failures


def write_manifest(path: Path, manifest: Manifest) -> None:
    """Write-then-replace so a crash mid-write cannot leave a half-written manifest behind."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(asdict(manifest), indent=2, sort_keys=True)
    with NamedTemporaryFile(
        dir=path.parent,
        prefix=f"{path.name}.",
        suffix=".tmp",
        delete=False,
        mode="w",
        encoding="utf-8",
    ) as f:
        tmp = Path(f.name)
        f.write(payload)
    tmp.replace(path)
    logger.info(
        "Wrote manifest to %s (%d tables, entry digest %s..., %d sampled entries)",
        path,
        len(manifest.row_counts),
        manifest.entry_digest[:8],
        len(manifest.sample),
    )


def read_manifest(path: Path) -> Manifest:
    payload = json.loads(path.read_text(encoding="utf-8"))
    sample = [EntrySample(**row) for row in payload["sample"]]
    return Manifest(
        version=payload["version"],
        created_at=payload["created_at"],
        instance_id=payload["instance_id"],
        row_counts=payload["row_counts"],
        entry_digest=payload["entry_digest"],
        sample=sample,
    )


def main(argv: list[str] | None = None) -> int:
    """`python -m evertold.ops.manifest write <path>` / `verify <path>`.

    `write` snapshots the current database; `verify` compares it against a previously
    written manifest, printing each failed check one per line and exiting 1 on any failure.
    """
    from evertold.db import session_scope

    parser = argparse.ArgumentParser(prog="python -m evertold.ops.manifest")
    subparsers = parser.add_subparsers(dest="command", required=True)
    write_parser = subparsers.add_parser("write", help="snapshot the current database")
    write_parser.add_argument("path", type=Path)
    verify_parser = subparsers.add_parser("verify", help="compare against a written manifest")
    verify_parser.add_argument("path", type=Path)
    args = parser.parse_args(argv)

    with session_scope() as session:
        if args.command == "write":
            manifest = build_manifest(session)
            write_manifest(args.path, manifest)
            print(f"Wrote manifest to {args.path}")
            return 0

        manifest = read_manifest(args.path)
        failures = verify(session, manifest)
        for failure in failures:
            print(f"FAIL {failure.check}: expected={failure.expected!r} actual={failure.actual!r}")
        if failures:
            print(f"{len(failures)} check(s) failed")
            return 1
        print("All checks passed")
        return 0


if __name__ == "__main__":
    sys.exit(main())
