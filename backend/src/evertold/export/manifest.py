"""What an archive says about itself, and the member names it is allowed to contain."""

from datetime import datetime

from evertold.export.canonical import Record, iso_date, iso_utc
from evertold.export.scope import ExportScope
from evertold.instance import get_instance_id

#: Version 2 adds `data/attachments.json` and the `media/` member class (see `MEDIA_PREFIX`
#: below). A version-1 archive still imports: nothing in the reader requires the new member.
FORMAT_VERSION = 2

MEMBER_MANIFEST = "manifest.json"
MEMBER_JOURNAL_MD = "journal.md"

#: Data members in FK-safe insert order. `PRAGMA foreign_keys=ON` (db.py:25) makes this order
#: load-bearing on import, so the writer and the reader share one list rather than two that
#: can drift: people before grants, life facts before the prompts that cite them, entries
#: before the prompts that are *about* them, `attachments` right after `entries` (its FK
#: target), shares last.
DATA_MEMBERS: tuple[str, ...] = (
    "data/journal.json",
    "data/people.json",
    "data/grants.json",
    "data/audiences.json",
    "data/audience_members.json",
    "data/life_facts.json",
    "data/entries.json",
    "data/attachments.json",
    "data/prompts.json",
    "data/entry_shares.json",
    "data/reactions.json",
)

ALL_MEMBERS: tuple[str, ...] = (MEMBER_MANIFEST, MEMBER_JOURNAL_MD, *DATA_MEMBERS)

#: Media members are named `media/<sha256>` — content-addressed, exactly as the blob store
#: names them, so the archive needs no filename mapping and a member's own name is its
#: integrity check. Not part of ALL_MEMBERS: the media set varies per archive, so the reader
#: matches this prefix plus a 64-hex-character name rather than an exact allowlist.
MEDIA_PREFIX = "media/"


def build_manifest(
    *,
    journal: Record,
    journaler_display_name: str,
    generated_by: Record,
    role: str,
    scope: ExportScope,
    counts: dict[str, int],
    includes_drafts: bool,
    includes_trash: bool,
    generated_at: datetime,
    media: Record,
) -> Record:
    """Assemble `manifest.json`'s content.

    `journal` and `generated_by` are already-built records (`journal_record`, a small dict for
    the actor) rather than ORM rows, so this function stays free of session/query concerns —
    exactly what `service.py` composes it into.

    `media` is `{"count": n, "bytes": total}` for the `media/` members actually written.
    `media["count"]` may be smaller than `counts["attachments"]` when several attachments
    share one blob (dedupe working, not a missing file) or when a blob is missing from disk
    (a real gap, logged separately by the caller).
    """
    return {
        "format_version": FORMAT_VERSION,
        "generated_at": iso_utc(generated_at),
        "instance_id": get_instance_id(),
        "generated_by": {
            "person_id": generated_by["id"],
            "display_name": generated_by["display_name"],
            "role": role,
        },
        "journal": {
            "id": journal["id"],
            "title": journal["title"],
            "journaler_display_name": journaler_display_name,
            "timezone": journal["timezone"],
        },
        "scope": {
            "kind": scope.kind.value,
            "entry_ids": list(scope.entry_ids) if scope.entry_ids else None,
            "occurred_from": iso_date(scope.occurred_from),
            "occurred_to": iso_date(scope.occurred_to),
            "era_label": scope.era_label,
        },
        "counts": counts,
        "includes_drafts": includes_drafts,
        "includes_trash": includes_trash,
        "media": media,
    }
