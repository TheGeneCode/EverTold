"""Orchestration: `ExportScope` in, a deterministic archive on disk out."""

import logging
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

from sqlalchemy.orm import Session

from evertold.attachments import blobs
from evertold.attachments.service import attachment_root
from evertold.export.archive import write_archive
from evertold.export.canonical import (
    attachment_record,
    audience_member_record,
    audience_record,
    dump_json,
    entry_record,
    entry_share_record,
    grant_record,
    journal_record,
    life_fact_record,
    person_public_record,
    person_record,
    prompt_record,
    reaction_record,
)
from evertold.export.manifest import (
    DATA_MEMBERS,
    MEDIA_PREFIX,
    MEMBER_JOURNAL_MD,
    MEMBER_MANIFEST,
    build_manifest,
)
from evertold.export.markdown import (
    MarkdownEntry,
    reaction_lines,
    reading_order_key,
    render_journal_md,
)
from evertold.export.scope import ExportScope, ScopedRows, resolve
from evertold.journals.service import NotFoundError
from evertold.models import Attachment, EntryStatus, Person, Reaction
from evertold.models.base import utcnow

logger = logging.getLogger(__name__)

#: Non-alphanumeric runs collapse to one hyphen, so `"Ruth / O'Neill \"Nan\""` becomes one
#: clean slug rather than a run of punctuation.
_SLUG_COLLAPSE = re.compile(r"[^a-z0-9]+")
_SLUG_MAX_LEN = 40


@dataclass(frozen=True)
class BuiltArchive:
    """A finished archive plus the name it should be downloaded under.

    Both come out of one `resolve()`: the filename is derived from the same rows the archive
    was built from, so an HTTP caller never has to re-run the permission query just to learn
    what to call the file.
    """

    path: Path
    filename: str


def build_export(
    session: Session, person_id: str, scope: ExportScope, *, generated_at: datetime | None = None
) -> BuiltArchive:
    """Build a deterministic archive for `scope` and name it, from a single scope resolution.

    The caller owns deleting `path`. `generated_at` is injectable so tests (and a
    byte-identity check across two builds) can pin the manifest's timestamp.
    """
    at = generated_at or utcnow()
    rows = resolve(session, person_id, scope)
    path = _write_scoped_archive(session, person_id, rows, scope, at)
    return BuiltArchive(path=path, filename=archive_filename(rows, scope, at))


def build_archive(
    session: Session, person_id: str, scope: ExportScope, *, generated_at: datetime | None = None
) -> Path:
    """`build_export` for callers that only want the bytes on disk."""
    return build_export(session, person_id, scope, generated_at=generated_at).path


def _write_scoped_archive(
    session: Session, person_id: str, rows: ScopedRows, scope: ExportScope, at: datetime
) -> Path:
    """Serialize already-resolved rows into a temp-file archive.

    Takes `rows` rather than resolving again: `resolve` is the permission query, and running
    it twice per export would double every read for a result that cannot legitimately differ.
    """
    serialize_person = person_record if rows.is_owner else person_public_record
    data_bytes: dict[str, bytes] = {
        "data/journal.json": dump_json(journal_record(rows.journal)),
        "data/people.json": dump_json([serialize_person(p) for p in rows.people]),
        "data/grants.json": dump_json([grant_record(g) for g in rows.grants]),
        "data/audiences.json": dump_json([audience_record(a) for a in rows.audiences]),
        "data/audience_members.json": dump_json(
            [audience_member_record(m) for m in rows.audience_members]
        ),
        "data/life_facts.json": dump_json([life_fact_record(f) for f in rows.life_facts]),
        "data/entries.json": dump_json([entry_record(e) for e in rows.entries]),
        "data/attachments.json": dump_json([attachment_record(a) for a in rows.attachments]),
        "data/prompts.json": dump_json([prompt_record(p) for p in rows.prompts]),
        "data/entry_shares.json": dump_json([entry_share_record(s) for s in rows.entry_shares]),
        "data/reactions.json": dump_json([reaction_record(r) for r in rows.reactions]),
    }

    root = attachment_root()
    media: list[tuple[str, Path]] = []
    media_bytes = 0
    missing: list[str] = []
    for sha256 in sorted({a.sha256 for a in rows.attachments}):
        try:
            path = blobs.resolve(root, sha256)
        except blobs.BlobMissingError:
            # A row with no file. The archive is still worth building — the family's words
            # are the irreplaceable part — so the member is skipped, the manifest's media
            # count reflects what is actually inside, and the omission is logged loudly.
            # `attachments/integrity.py` is where a Steward sees this properly.
            missing.append(sha256)
            continue
        media.append((f"{MEDIA_PREFIX}{sha256}", path))
        media_bytes += path.stat().st_size
    if missing:
        logger.error(
            "Export for journal %s is missing %d attachment file(s): %s",
            rows.journal.id,
            len(missing),
            ", ".join(missing),
        )

    live_reactions_by_entry: dict[str, list[Reaction]] = {}
    for reaction in rows.reactions:
        if reaction.deleted_at is None:
            live_reactions_by_entry.setdefault(reaction.entry_id, []).append(reaction)

    live_attachments_by_entry: dict[str, list[Attachment]] = {}
    for attachment in rows.attachments:
        if attachment.deleted_at is None:
            live_attachments_by_entry.setdefault(attachment.entry_id, []).append(attachment)

    markdown_entries = [
        MarkdownEntry(
            entry,
            rows.questions.get(entry.id),
            reactions=reaction_lines(live_reactions_by_entry.get(entry.id, [])),
            attachments=tuple(live_attachments_by_entry.get(entry.id, [])),
        )
        for entry in sorted(rows.entries, key=reading_order_key)
    ]
    journal_md_bytes = render_journal_md(
        rows.journal, rows.journaler_display_name, markdown_entries
    ).encode("utf-8")

    actor = session.get(Person, person_id)
    if actor is None:
        # `resolve` already confirmed this person is the journaler, a grant holder, or a
        # Steward, all of which imply an existing Person row (FK-backed in every case) —
        # this branch guards the type, not a reachable state.
        raise NotFoundError("We couldn't find that journal.")
    is_journaler = rows.journal.journaler_person_id == person_id
    role = "journaler" if is_journaler else ("steward" if actor.is_steward else "viewer")

    counts = {
        "journal": 1,
        "people": len(rows.people),
        "grants": len(rows.grants),
        "audiences": len(rows.audiences),
        "audience_members": len(rows.audience_members),
        "life_facts": len(rows.life_facts),
        "entries": len(rows.entries),
        "attachments": len(rows.attachments),
        "prompts": len(rows.prompts),
        "entry_shares": len(rows.entry_shares),
        "reactions": len(rows.reactions),
    }

    manifest_bytes = dump_json(
        build_manifest(
            journal=journal_record(rows.journal),
            journaler_display_name=rows.journaler_display_name,
            generated_by=person_record(actor),
            role=role,
            scope=scope,
            counts=counts,
            # What the manifest claims must match what `rows.entries` actually holds, not the
            # caller's role — `is_owner` says who *may* see drafts/trash, not whether this
            # particular archive contains any (an owner's selection scope, or a journal with
            # none, legitimately has neither).
            includes_drafts=any(entry.status != EntryStatus.published for entry in rows.entries),
            includes_trash=any(entry.deleted_at is not None for entry in rows.entries),
            generated_at=at,
            media={"count": len(media), "bytes": media_bytes},
        )
    )

    members = [
        (MEMBER_MANIFEST, manifest_bytes),
        (MEMBER_JOURNAL_MD, journal_md_bytes),
        *[(name, data_bytes[name]) for name in DATA_MEMBERS],
    ]
    # `delete=False`: the caller owns deleting the file after streaming it (phase 4). The
    # `with` block only closes the handle `NamedTemporaryFile` opened; the file itself stays.
    with NamedTemporaryFile(delete=False, suffix=".zip") as tmp:
        target = Path(tmp.name)
    return write_archive(target, members, media)


def archive_filename(rows: ScopedRows, scope: ExportScope, generated_at: datetime) -> str:
    """`evertold-{journaler-slug}-{date}.zip`.

    Never derived from a title a person typed without this scrub — the value lands in a
    `Content-Disposition` header in phase 4.
    """
    del scope  # part of the phase-3 signature; phase 4's filename does not vary by scope kind
    collapsed = _SLUG_COLLAPSE.sub("-", rows.journaler_display_name.lower()).strip("-")
    slug = collapsed[:_SLUG_MAX_LEN].strip("-") or "journal"
    return f"evertold-{slug}-{generated_at:%Y-%m-%d}.zip"
