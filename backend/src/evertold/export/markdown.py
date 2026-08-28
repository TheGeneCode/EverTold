"""`journal.md`: the archive member a family can read with no software at all.

Rendered from rows the caller has already been allowed to see — this module runs no queries,
so `export/scope.py` stays the single place that decides what an archive contains.
"""

import logging
from dataclasses import dataclass
from datetime import date, datetime

from evertold.export.dates import memory_date_words
from evertold.export.manifest import MEDIA_PREFIX
from evertold.models import Attachment, Entry, EntryStatus, Journal, Reaction

logger = logging.getLogger(__name__)

_UNTITLED = "Untitled"


@dataclass(frozen=True)
class MarkdownEntry:
    """One entry plus the question that sparked it, if any.

    `question` is passed in rather than read off `Entry.answered_prompt_text` so the renderer
    stays query-free: resolving that property fires a lazy join, which inside a loop over 400
    entries is 400 queries the caller cannot see.
    """

    entry: Entry
    question: str | None
    #: Pre-rendered "Jill sent a heart ❤️" lines, in the order they should read. Passed in
    #: rather than derived here for the same reason `question` is: this module runs no queries,
    #: and resolving `Reaction.person` inside a loop over 400 entries is 400 queries the caller
    #: cannot see.
    reactions: tuple[str, ...] = ()
    #: Live attachments on this entry, position-ordered. Tombstoned ones are deliberately
    #: excluded by the caller before this is built — the readable document is the story as it
    #: stands, not an audit trail (`data/attachments.json` is where a trashed one still lives).
    attachments: tuple[Attachment, ...] = ()


def reading_order_key(entry: Entry) -> tuple[int, date, datetime, str]:
    """Memory-date then written, oldest first, undated last.

    The `created_at` and `id` legs are not decoration: `created_at` is second-resolution, and
    two memories dated to the same year and written in the same second must still order
    identically on every run or the archive stops being byte-stable.
    """
    undated = entry.occurred_start is None
    return (
        1 if undated else 0,
        entry.occurred_start or date.min,
        entry.created_at,
        entry.id,
    )


def render_journal_md(
    journal: Journal,
    journaler_display_name: str,
    entries: list[MarkdownEntry],
) -> str:
    """The whole document, newline-terminated."""
    ordered = sorted(entries, key=lambda item: reading_order_key(item.entry))
    logger.debug("Rendering journal.md for journal %s (%d entries)", journal.id, len(ordered))
    sections = [_header_section(journal, journaler_display_name, len(ordered))]
    sections.extend(_entry_section(item) for item in ordered)
    return "\n\n---\n\n".join(sections) + "\n"


def _header_section(journal: Journal, journaler_display_name: str, count: int) -> str:
    return f"# {journal.title}\n\nThe memories of {journaler_display_name}.\n\n{count} memories."


def _entry_section(item: MarkdownEntry) -> str:
    entry = item.entry
    blocks = [
        f"## {entry.title or _UNTITLED}",
        f"*{_date_words(entry)}*",
    ]
    if item.question is not None:
        blocks.append("\n".join(f"> {line}" for line in item.question.split("\n")))
    blocks.append(_strip_trailing_whitespace(entry.body))
    if item.attachments:
        blocks.append("\n".join(f"*{line}*" for line in attachment_lines(item.attachments)))
    if item.reactions:
        blocks.append("\n".join(f"- {line}" for line in item.reactions))
    flags = _flag_lines(entry)
    if flags:
        blocks.append("\n\n".join(flags))
    return "\n\n".join(blocks)


def _date_words(entry: Entry) -> str:
    return memory_date_words(
        entry.occurred_precision, entry.occurred_start, entry.occurred_end, entry.era_label
    )


def _duration_words(duration_ms: int | None) -> str | None:
    if duration_ms is None:
        return None
    total_seconds = duration_ms // 1000
    minutes, seconds = divmod(total_seconds, 60)
    return f"{minutes}:{seconds:02d}"


def attachment_lines(attachments: tuple[Attachment, ...]) -> tuple[str, ...]:
    """One line per live attachment — "Photo: media/3fa91c…e2 — "Nan on the pier"" or
    "Recording (2:14): media/7b02de…41" — so a family opening `media/` finds a caption next
    to each hex-named file rather than 300 files and no way to tell what they are. Position
    order, matching `MarkdownEntry.attachments`.
    """
    lines: list[str] = []
    for attachment in attachments:
        label = "Photo" if attachment.kind.value == "photo" else "Recording"
        duration = _duration_words(attachment.duration_ms)
        if duration is not None:
            label = f"{label} ({duration})"
        line = f"{label}: {MEDIA_PREFIX}{attachment.sha256}"
        if attachment.caption:
            line = f'{line} — "{attachment.caption}"'
        lines.append(line)
    return tuple(lines)


_UNNAMED_EMOJI = "something"
_UNKNOWN_REACTOR = "Someone"


def reaction_lines(reactions: list[Reaction]) -> tuple[str, ...]:
    """`reactions` (one entry's **live** reactions) as "Jill sent a heart ❤️ and a hug 🫂"
    lines, newest reactor first — mirroring `frontend/src/lib/journaler/reactionSentences.ts`
    so a Journaler reads the same wording on their phone and in the archive they walk away
    with. A Journaler is never shown a bare emoji: `label` degrades to "something" and a
    missing display name degrades to "Someone", never to a blank.

    Reads `reaction.person`/`reaction.label` off already-loaded objects — `Reaction.person` is
    `selectin`-batched at query time (`models/reaction.py`), so this fires no queries of its
    own and the module docstring's "no queries" promise holds.
    """
    by_person: dict[str, list[Reaction]] = {}
    for reaction in reactions:
        by_person.setdefault(reaction.person_id, []).append(reaction)

    lines: list[tuple[str, str]] = []
    for group in by_person.values():
        ordered = sorted(group, key=lambda r: (r.created_at, r.id))
        name = ordered[0].person_display_name or _UNKNOWN_REACTOR
        latest = max(r.created_at for r in ordered)
        gifts = [f"{r.label or _UNNAMED_EMOJI} {r.emoji}" for r in ordered]
        lines.append((latest.isoformat(), f"{name} sent {_join_gifts(gifts)}"))

    lines.sort(key=lambda item: item[0], reverse=True)
    return tuple(text for _, text in lines)


def _join_gifts(gifts: list[str]) -> str:
    """ "a heart ❤️", "a heart ❤️ and a hug 🫂", "a heart ❤️, a hug 🫂 and a smile 😊"."""
    if len(gifts) == 1:
        return gifts[0]
    return f"{', '.join(gifts[:-1])} and {gifts[-1]}"


def _flag_lines(entry: Entry) -> list[str]:
    lines = []
    if entry.status == EntryStatus.draft:
        lines.append("_Unfinished draft — not shared with anyone._")
    if entry.deleted_at is not None:
        lines.append("_In the trash._")
    return lines


def _strip_trailing_whitespace(body: str) -> str:
    return "\n".join(line.rstrip() for line in body.split("\n"))
