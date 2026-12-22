"""Canonical JSON: the one place a domain row becomes bytes in an archive.

Two rules make byte-identity a real property rather than an aspiration: keys are sorted and
the indent is fixed, so two runs over equal data produce equal bytes; and `ensure_ascii=False`
keeps a family's own accents and names legible when they open the file, instead of `\\u00e9`.

Every record function lists its fields **explicitly**. Reflecting over `__table__.columns`
would be shorter and would silently begin exporting `password_hash` the day somebody adds a
column to `person`. An archive is a file that gets emailed and left on laptops; what it
contains is a decision, not a consequence.
"""

import json
from datetime import UTC, date, datetime
from typing import Any

from evertold.models import (
    Attachment,
    Audience,
    AudienceMember,
    Entry,
    EntryShare,
    Grant,
    Journal,
    LifeFact,
    Person,
    Prompt,
    Reaction,
)

JsonValue = str | int | float | bool | None | list[Any] | dict[str, Any]
Record = dict[str, JsonValue]


def iso_utc(value: datetime | None) -> str | None:
    """An aware UTC datetime as a round-trippable ISO string.

    `UTCDateTime` guarantees reads are aware UTC, but a caller constructing a record from a
    freshly built (not yet flushed) object can hand over anything, so normalise rather than
    assume: `astimezone(UTC)` on an aware value is a no-op, and a naive value would otherwise
    encode a time that is silently in some other zone.
    """
    if value is None:
        return None
    if value.tzinfo is None:
        raise ValueError("naive datetime rejected; archives store aware UTC")
    return value.astimezone(UTC).isoformat()


def iso_date(value: date | None) -> str | None:
    return None if value is None else value.isoformat()


def dump_json(payload: JsonValue) -> bytes:
    """Canonical UTF-8 bytes for one archive member, newline-terminated."""
    text = json.dumps(payload, sort_keys=True, ensure_ascii=False, indent=2)
    return (text + "\n").encode("utf-8")


def journal_record(journal: Journal) -> Record:
    """A journal's own fields; membership and sharing live in grant/audience records."""
    return {
        "id": journal.id,
        "journaler_person_id": journal.journaler_person_id,
        "title": journal.title,
        "default_audience_id": journal.default_audience_id,
        "cadence": journal.cadence.value,
        "cadence_n": journal.cadence_n,
        "timezone": journal.timezone,
        "created_at": iso_utc(journal.created_at),
    }


def person_record(person: Person) -> Record:
    """A person's own fields. NEVER password_hash — see module docstring."""
    return {
        "id": person.id,
        "display_name": person.display_name,
        "is_steward": person.is_steward,
        "email": person.email,
        "email_verified_at": iso_utc(person.email_verified_at),
        "phone": person.phone,
        "created_at": iso_utc(person.created_at),
    }


def person_public_record(person: Person) -> Record:
    """`person_record` as a non-owner archive carries it: same keys, contact details withheld
    (null). A Viewer's export must not hand them the family's emails and phone numbers;
    importers already ignore these fields (`importer/apply.py::_apply_people`)."""
    return {**person_record(person), "email": None, "email_verified_at": None, "phone": None}


def grant_record(grant: Grant) -> Record:
    return {
        "journal_id": grant.journal_id,
        "person_id": grant.person_id,
        "role": grant.role.value,
    }


def audience_record(audience: Audience) -> Record:
    return {
        "id": audience.id,
        "journal_id": audience.journal_id,
        "name": audience.name,
    }


def audience_member_record(member: AudienceMember) -> Record:
    return {
        "audience_id": member.audience_id,
        "person_id": member.person_id,
    }


def entry_record(entry: Entry) -> Record:
    """An entry's own fields.

    NOT answered_prompt_text: it is derived from the prompt join, and storing derived state
    in a canonical record makes import non-idempotent. journal.md carries the human-facing
    question instead.
    """
    return {
        "id": entry.id,
        "journal_id": entry.journal_id,
        "title": entry.title,
        "body": entry.body,
        "status": entry.status.value,
        "visibility": entry.visibility.value,
        "occurred_precision": entry.occurred_precision.value,
        "occurred_start": iso_date(entry.occurred_start),
        "occurred_end": iso_date(entry.occurred_end),
        "era_label": entry.era_label,
        "answered_prompt_id": entry.answered_prompt_id,
        "telling_group_id": entry.telling_group_id,
        "conflict_of_entry_id": entry.conflict_of_entry_id,
        "rev": entry.rev,
        "created_at": iso_utc(entry.created_at),
        "updated_at": iso_utc(entry.updated_at),
        "deleted_at": iso_utc(entry.deleted_at),
    }


def attachment_record(attachment: Attachment) -> Record:
    """One attachment, as the archive stores it.

    `sha256` is the join to the archive's `media/<sha256>` member — the record does not carry
    a filename or a path, because the blob store has neither. `original_filename` travels as
    information about where the file came from, never as somewhere to write it.
    """
    return {
        "id": attachment.id,
        "entry_id": attachment.entry_id,
        "kind": attachment.kind.value,
        "sha256": attachment.sha256,
        "mime": attachment.mime,
        "size_bytes": attachment.size_bytes,
        "original_filename": attachment.original_filename,
        "caption": attachment.caption,
        "position": attachment.position,
        "width": attachment.width,
        "height": attachment.height,
        "duration_ms": attachment.duration_ms,
        "transcript": attachment.transcript,
        "rev": attachment.rev,
        "created_at": iso_utc(attachment.created_at),
        "updated_at": iso_utc(attachment.updated_at),
        "deleted_at": iso_utc(attachment.deleted_at),
    }


def entry_share_record(share: EntryShare) -> Record:
    return {
        "id": share.id,
        "entry_id": share.entry_id,
        "audience_id": share.audience_id,
        "person_id": share.person_id,
    }


def reaction_record(reaction: Reaction) -> Record:
    """One reaction, including its English `label`.

    `label` is derived, and `entry_record`'s docstring rightly refuses to write derived state
    into a canonical record. This is the deliberate exception, for the same reason the feature
    exists at all: an archive is a file a family opens years later with no software, and a bare
    "❤️" in a JSON column is exactly the puzzle a Journaler is never handed on screen. It is
    written as documentation and **ignored on import** — `importer/apply.py` rebuilds the row
    from `emoji` alone — so idempotency is unaffected. Do not add it to any comparison key.
    """
    return {
        "id": reaction.id,
        "entry_id": reaction.entry_id,
        "person_id": reaction.person_id,
        "emoji": reaction.emoji,
        "label": reaction.label,
        "rev": reaction.rev,
        "created_at": iso_utc(reaction.created_at),
        "updated_at": iso_utc(reaction.updated_at),
        "deleted_at": iso_utc(reaction.deleted_at),
    }


def prompt_record(prompt: Prompt) -> Record:
    return {
        "id": prompt.id,
        "journal_id": prompt.journal_id,
        "author_person_id": prompt.author_person_id,
        "source": prompt.source.value,
        "template_text": prompt.template_text,
        "rendered_text": prompt.rendered_text,
        "category": prompt.category,
        "parent_prompt_id": prompt.parent_prompt_id,
        "about_entry_id": prompt.about_entry_id,
        "telling_group_id": prompt.telling_group_id,
        "reservoir_prompt_id": prompt.reservoir_prompt_id,
        "source_fact_id": prompt.source_fact_id,
        "render_context": prompt.render_context,
        "state": prompt.state.value,
        "visibility": prompt.visibility.value,
        "snooze_until": iso_utc(prompt.snooze_until),
        "offered_at": iso_utc(prompt.offered_at),
        "position": prompt.position,
        "rev": prompt.rev,
        "created_at": iso_utc(prompt.created_at),
        "updated_at": iso_utc(prompt.updated_at),
        "deleted_at": iso_utc(prompt.deleted_at),
    }


def life_fact_record(fact: LifeFact) -> Record:
    return {
        "id": fact.id,
        "journal_id": fact.journal_id,
        "kind": fact.kind.value,
        "relation": None if fact.relation is None else fact.relation.value,
        "role": fact.role,
        "name": fact.name,
        "birth_year": fact.birth_year,
        "death_year": fact.death_year,
        "start_year": fact.start_year,
        "end_year": fact.end_year,
        "details": fact.details,
        "status": fact.status.value,
        "suggested_by_person_id": fact.suggested_by_person_id,
        "rev": fact.rev,
        "created_at": iso_utc(fact.created_at),
        "updated_at": iso_utc(fact.updated_at),
        "deleted_at": iso_utc(fact.deleted_at),
    }


#: Fields the importer writes for each collection, in the archive's own key order. Phase 6's
#: "identical" check compares a record against these keys minus the ones below. `label` is
#: `reaction_record`'s deliberate derived-state exception (see its docstring): it is written
#: for a family reading the archive with no software, but recomputed from `emoji` on import, so
#: comparing it would report every reaction as "changed" the day the curated-name table improves.
CONTENT_EXCLUDED = frozenset({"rev", "updated_at", "label"})
