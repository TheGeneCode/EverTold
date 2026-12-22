"""Applying an import: id-preserving, rev-preserving, all-or-nothing.

Writes go through SQLAlchemy **Core**, not the ORM, and that is the whole design. The
`before_flush` listener in `sync/revision.py` stamps a fresh `rev` on every ORM write; letting
it run here would renumber a restored journal, invalidate every client's sync cursor, and make
a re-export incomparable to the archive it came from. Core statements never enter
`session.new`/`session.dirty`, so the listener does not see them — while SQL triggers still
fire, which is what keeps `entry_fts` correct without a rebuild.

Because the stamper is bypassed, this module is responsible for the columns it would have set:
`rev`, `created_at` and `updated_at` all come from the archive, verbatim.

Everything runs on the session's own transaction and ends in one `session.commit()`; any
exception before that point is followed by `session.rollback()`, so a failed import leaves the
instance exactly as it was — with one deliberate exception. An entry conflict is handled by
`create_conflict_copy`, which commits its own draft immediately (unchanged from how the sync
push path already uses it). That copy, and anything already written earlier in the same apply,
survives even if a later step in the same import fails: "memories are sacred" outranks "this
one import was all-or-nothing" the moment a conflict copy exists to protect. The same holds
for the snapshot copy taken of a local entry an import overwrites with different content.
"""

import logging
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy import text
from sqlalchemy.orm import Session

from evertold.attachments import blobs
from evertold.attachments.mime import MediaType, UnsupportedMediaError, sniff_stream
from evertold.attachments.service import attachment_root
from evertold.config import get_settings
from evertold.importer.people import PersonAction, PersonDecision, resolve_id_map
from evertold.importer.plan import Disposition, ImportPlan
from evertold.importer.reader import Archive, key_of
from evertold.journals.service import create_conflict_copy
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
    PromptVisibility,
    Reaction,
    ReservoirPrompt,
    TranscriptSource,
    TranscriptStatus,
)

logger = logging.getLogger(__name__)

__all__ = ["ImportApplyError", "ImportResult", "apply_plan"]


class ImportApplyError(Exception):
    """An import that could not be applied. The message is shown to the Steward.

    Raised only for internal consistency failures (a disposition promising a local row that
    turns out not to be there) — the ordinary "the archive is malformed" and "the decisions
    are invalid" cases are already caught earlier, by `read_archive` and `resolve_id_map`.
    """


@dataclass(frozen=True)
class ImportResult:
    #: Same shape as `ImportPlan.counts()` — literally that value, since apply always writes
    #: exactly what the plan classified. "Did apply agree with the dry run" is then a
    #: structural fact, not something this module has to separately prove.
    applied: dict[str, dict[str, int]]
    conflict_copy_ids: list[str]
    created_person_ids: list[str]
    restored_grant_person_ids: list[str]
    skipped_person_ids: list[str]
    #: Rows dropped outright because they referenced a skipped/unmapped person or an audience
    #: that was never imported. Field-level nulling (a missing reservoir prompt, an unmapped
    #: author) is not counted here — the row still lands, just with that one reference cleared.
    #: An attachment whose media member is missing or tampered is counted here too — see
    #: `_apply_attachments`.
    dropped_references: int
    #: Attachments whose blob landed (or was already present) and whose row was written — the
    #: number a Steward sees as "N photos and recordings", not a count of distinct files on
    #: disk (several rows can share one deduped blob).
    imported_blob_count: int
    rev_counter_after: int
    #: Private draft copies of local entries an import overwrote with different content —
    #: the pre-import version, kept beside the replacement.
    preserved_copy_ids: list[str]
    #: Audience memberships in the archive that were not restored because the person's
    #: "restore access" box was not ticked.
    withheld_memberships: int


def _parse_dt(value: str | None) -> datetime | None:
    return None if value is None else datetime.fromisoformat(value)


def _parse_date(value: str | None) -> date | None:
    return None if value is None else date.fromisoformat(value)


def _remap_person(person_id: str | None, id_map: dict[str, str]) -> str | None:
    """A referenced person id, translated to its local id — or `None` if it has none.

    Covers both an explicitly skipped person and one no decision ever named; apply treats
    both the same way, since neither has a local row to point at.
    """
    if person_id is None:
        return None
    return id_map.get(person_id)


def _apply_people(
    session: Session,
    archive: Archive,
    decisions: list[PersonDecision],
) -> list[str]:
    """`create` decisions insert an unclaimed local person; `map` and `skip` insert nothing."""
    archive_people_by_id = {record["id"]: record for record in archive.people}
    created_person_ids: list[str] = []

    rows: list[dict[str, Any]] = []
    for decision in decisions:
        if decision.action != PersonAction.create:
            continue
        record = archive_people_by_id[decision.archive_person_id]
        rows.append(
            {
                "id": record["id"],
                "display_name": record["display_name"],
                # Never True: an archive must not be able to manufacture a Steward.
                "is_steward": False,
                # Unclaimed: nobody signs in as this person until the Steward re-invites
                # them. Carrying over the archive's email/phone would silently attach live
                # contact details to a row nobody has claimed yet.
                "email": None,
                "email_verified_at": None,
                "phone": None,
                "password_hash": None,
                "created_at": _parse_dt(record["created_at"]),
            }
        )
        created_person_ids.append(record["id"])

    if rows:
        session.execute(sa.insert(Person), rows)
    logger.info("Import: created %d unclaimed person(s)", len(created_person_ids))
    return created_person_ids


def _apply_journal(
    session: Session,
    archive: Archive,
    disposition: Disposition,
    id_map: dict[str, str],
) -> None:
    if disposition == Disposition.identical:
        return
    if disposition == Disposition.conflict:
        logger.warning(
            "Import: local journal %s differs from the archive's — left untouched",
            archive.journal_id,
        )
        return

    record = archive.journal
    journaler_local_id = id_map.get(record["journaler_person_id"])
    if journaler_local_id is None:
        # resolve_id_map refuses to skip the journaler, so every valid decision set reaches
        # here with a mapping — this is a defensive check against a caller-assembled plan
        # that skipped that validation, not a reachable state through the API route.
        raise ImportApplyError("The journal's writer has no local person to belong to.")

    session.execute(
        sa.insert(Journal),
        [
            {
                "id": record["id"],
                "journaler_person_id": journaler_local_id,
                "title": record["title"],
                "default_audience_id": record["default_audience_id"],
                "cadence": record["cadence"],
                "cadence_n": record["cadence_n"],
                "timezone": record["timezone"],
                "created_at": _parse_dt(record["created_at"]),
            }
        ],
    )
    logger.info("Import: created journal %s", record["id"])


def _apply_audiences(
    session: Session, archive: Archive, records_by_key: dict[tuple[str, str], Disposition]
) -> None:
    rows = [
        {"id": record["id"], "journal_id": record["journal_id"], "name": record["name"]}
        for record in archive.audiences
        if records_by_key[("audiences", key_of("data/audiences.json", record))] == Disposition.new
    ]
    if rows:
        session.execute(sa.insert(Audience), rows)
    logger.info("Import: created %d audience(s)", len(rows))


def _apply_audience_members(
    session: Session,
    archive: Archive,
    records_by_key: dict[tuple[str, str], Disposition],
    id_map: dict[str, str],
    grant_restores: set[str],
) -> tuple[int, int]:
    """Create the new audience memberships; returns `(dropped, withheld)`.

    A membership is reading access, so it needs the same per-person consent as a grant: one
    whose person is not in `grant_restores` is withheld.
    """
    rows: list[dict[str, Any]] = []
    dropped = 0
    withheld = 0
    for record in archive.audience_members:
        key = key_of("data/audience_members.json", record)
        if records_by_key[("audience_members", key)] != Disposition.new:
            continue
        local_person_id = _remap_person(record["person_id"], id_map)
        if local_person_id is None:
            dropped += 1
            logger.info("Import: dropped audience membership %s — person not imported", key)
            continue
        # After the remap so a skipped person is still counted as dropped, not withheld;
        # nothing is written for either.
        if record["person_id"] not in grant_restores:
            withheld += 1
            logger.info("Import: withheld audience membership %s (not selected for restore)", key)
            continue
        # Belt and braces. `apply_plan` takes `plan` and `decisions` as separate arguments, so
        # a caller can hand it a plan built from a *different* set of decisions than the ones
        # being applied — and then a stale `new` would insert over an occupied composite PK.
        # Failing an import halfway with an IntegrityError is a worse answer than doing
        # nothing, so the mapped key is checked directly.
        if session.get(AudienceMember, (record["audience_id"], local_person_id)) is not None:
            continue
        rows.append({"audience_id": record["audience_id"], "person_id": local_person_id})

    if rows:
        session.execute(sa.insert(AudienceMember), rows)
    logger.info("Import: created %d audience membership(s)", len(rows))
    return dropped, withheld


def _apply_grants(
    session: Session,
    archive: Archive,
    records_by_key: dict[tuple[str, str], Disposition],
    id_map: dict[str, str],
    grant_restores: set[str],
) -> list[str]:
    rows: list[dict[str, Any]] = []
    restored: list[str] = []
    for record in archive.grants:
        key = key_of("data/grants.json", record)
        if records_by_key[("grants", key)] != Disposition.new:
            continue
        archive_person_id = record["person_id"]
        if archive_person_id not in grant_restores:
            logger.info("Import: withheld grant %s (not selected for restore)", key)
            continue
        local_person_id = id_map.get(archive_person_id)
        if local_person_id is None:
            continue
        # Same reasoning as the audience-membership check above: a plan built from decisions
        # other than these ones must not be able to turn an import into an IntegrityError.
        if session.get(Grant, (record["journal_id"], local_person_id)) is not None:
            continue
        rows.append(
            {
                "journal_id": record["journal_id"],
                "person_id": local_person_id,
                "role": record["role"],
            }
        )
        restored.append(local_person_id)

    if rows:
        session.execute(sa.insert(Grant), rows)
    logger.info("Import: restored %d grant(s)", len(rows))
    return restored


def _life_fact_row(record: dict[str, Any], id_map: dict[str, str]) -> dict[str, Any]:
    return {
        "id": record["id"],
        "journal_id": record["journal_id"],
        "kind": record["kind"],
        "relation": record["relation"],
        "role": record["role"],
        "name": record["name"],
        "birth_year": record["birth_year"],
        "death_year": record["death_year"],
        "start_year": record["start_year"],
        "end_year": record["end_year"],
        "details": record["details"],
        "status": record["status"],
        "suggested_by_person_id": _remap_person(record["suggested_by_person_id"], id_map),
        "rev": record["rev"],
        "created_at": _parse_dt(record["created_at"]),
        "updated_at": _parse_dt(record["updated_at"]),
        "deleted_at": _parse_dt(record["deleted_at"]),
    }


def _entry_row(record: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": record["id"],
        "journal_id": record["journal_id"],
        "title": record["title"],
        "body": record["body"],
        "status": record["status"],
        "visibility": record["visibility"],
        "occurred_precision": record["occurred_precision"],
        "occurred_start": _parse_date(record["occurred_start"]),
        "occurred_end": _parse_date(record["occurred_end"]),
        "era_label": record["era_label"],
        "answered_prompt_id": record["answered_prompt_id"],
        # `.get`: archives taken before shared questions have no key, and no link is the
        # truthful import.
        "telling_group_id": record.get("telling_group_id"),
        "conflict_of_entry_id": record["conflict_of_entry_id"],
        "rev": record["rev"],
        "created_at": _parse_dt(record["created_at"]),
        "updated_at": _parse_dt(record["updated_at"]),
        "deleted_at": _parse_dt(record["deleted_at"]),
    }


def _prompt_row(session: Session, record: dict[str, Any], id_map: dict[str, str]) -> dict[str, Any]:
    reservoir_prompt_id = record["reservoir_prompt_id"]
    reservoir_missing = (
        reservoir_prompt_id is not None
        and session.get(ReservoirPrompt, reservoir_prompt_id) is None
    )
    if reservoir_missing:
        # The reservoir is global product content, not archive content — a prompt drawn from
        # a reservoir question this instance never seeded would otherwise fail its FK.
        reservoir_prompt_id = None

    return {
        "id": record["id"],
        "journal_id": record["journal_id"],
        "author_person_id": _remap_person(record["author_person_id"], id_map),
        "source": record["source"],
        "template_text": record["template_text"],
        "rendered_text": record["rendered_text"],
        "category": record["category"],
        "parent_prompt_id": record["parent_prompt_id"],
        "about_entry_id": record["about_entry_id"],
        # `.get`: archives taken before shared questions have no key, and no link is the
        # truthful import.
        "telling_group_id": record.get("telling_group_id"),
        "reservoir_prompt_id": reservoir_prompt_id,
        "source_fact_id": record["source_fact_id"],
        "render_context": record["render_context"],
        "state": record["state"],
        # `.get`, not `[...]`: an archive taken before this column existed has no key, and a
        # question asked then was asked when the only audience was the Journaler and the asker.
        # Importing it as anything but private would publish it retroactively.
        "visibility": record.get("visibility", PromptVisibility.private.value),
        "snooze_until": _parse_dt(record["snooze_until"]),
        "offered_at": _parse_dt(record["offered_at"]),
        "position": record["position"],
        "rev": record["rev"],
        "created_at": _parse_dt(record["created_at"]),
        "updated_at": _parse_dt(record["updated_at"]),
        "deleted_at": _parse_dt(record["deleted_at"]),
    }


def _apply_life_facts(
    session: Session,
    archive: Archive,
    records_by_key: dict[tuple[str, str], Disposition],
    id_map: dict[str, str],
) -> None:
    for record in archive.life_facts:
        key = key_of("data/life_facts.json", record)
        disposition = records_by_key[("life_facts", key)]
        if disposition == Disposition.identical:
            continue
        if disposition == Disposition.conflict:
            # A life fact is not a memory; a conflicting archive copy is reported, not
            # duplicated beside the local one.
            logger.info("Import: life fact %s conflicts locally — kept, archive copy dropped", key)
            continue
        row = _life_fact_row(record, id_map)
        if disposition == Disposition.new:
            session.execute(sa.insert(LifeFact), [row])
        elif disposition == Disposition.updated:
            if session.get(LifeFact, key) is None:
                raise ImportApplyError(f"We couldn't find the local life fact {key}.")
            session.execute(sa.update(LifeFact).where(LifeFact.id == key).values(**row))


#: Content fields whose overwrite triggers a snapshot copy of the local entry.
_SNAPSHOT_FIELDS = (
    "title",
    "body",
    "occurred_precision",
    "occurred_start",
    "occurred_end",
    "era_label",
)


def _apply_entries(
    session: Session,
    archive: Archive,
    records_by_key: dict[tuple[str, str], Disposition],
) -> tuple[list[str], list[str]]:
    """Write entries; returns `(conflict_copy_ids, preserved_copy_ids)`."""
    conflict_copy_ids: list[str] = []
    preserved_copy_ids: list[str] = []
    for record in archive.entries:
        key = key_of("data/entries.json", record)
        disposition = records_by_key[("entries", key)]
        if disposition == Disposition.identical:
            continue
        if disposition == Disposition.conflict:
            local_entry = session.get(Entry, key)
            if local_entry is None:
                raise ImportApplyError(f"We couldn't find the local entry {key}.")
            copy = create_conflict_copy(
                session,
                local_entry,
                fields={
                    "title": record["title"],
                    "body": record["body"],
                    "occurred_precision": record["occurred_precision"],
                    "occurred_start": _parse_date(record["occurred_start"]),
                    "occurred_end": _parse_date(record["occurred_end"]),
                    "era_label": record["era_label"],
                },
            )
            conflict_copy_ids.append(copy.id)
            continue
        row = _entry_row(record)
        if disposition == Disposition.new:
            session.execute(sa.insert(Entry), [row])
        elif disposition == Disposition.updated:
            existing = session.get(Entry, key)
            if existing is None:
                raise ImportApplyError(f"We couldn't find the local entry {key}.")
            # Memories are sacred: the version an import replaces is kept beside it as a
            # private draft, exactly like a sync conflict copy. This commits mid-apply — the
            # same accepted trade-off the module docstring documents for conflicts.
            if any(getattr(existing, f) != row[f] for f in _SNAPSHOT_FIELDS):
                preserved_copy_ids.append(create_conflict_copy(session, existing, fields={}).id)
            session.execute(sa.update(Entry).where(Entry.id == key).values(**row))
    return conflict_copy_ids, preserved_copy_ids


def _attachment_row(record: dict[str, Any], media: MediaType) -> dict[str, Any]:
    """One archive attachment as an `Attachment` kwargs dict.

    The archive's `mime`/`kind` are labels, never trusted: both come from `media`, the type
    sniffed from the blob's own bytes.
    """
    return {
        "id": record["id"],
        "entry_id": record["entry_id"],
        "kind": media.kind.value,
        "sha256": record["sha256"],
        "mime": media.mime,
        "size_bytes": record["size_bytes"],
        "original_filename": record["original_filename"],
        "caption": record["caption"],
        "position": record["position"],
        "width": record["width"],
        "height": record["height"],
        "duration_ms": record["duration_ms"],
        "transcript": record["transcript"],
        # Imported recordings without words are not auto-queued: that is a Steward choice.
        "transcript_status": (
            TranscriptStatus.done if record["transcript"] is not None else TranscriptStatus.none
        ),
        "transcript_source": TranscriptSource.machine if record["transcript"] is not None else None,
        "rev": record["rev"],
        "created_at": _parse_dt(record["created_at"]),
        "updated_at": _parse_dt(record["updated_at"]),
        "deleted_at": _parse_dt(record["deleted_at"]),
    }


def _stream_member(zf: zipfile.ZipFile, name: str) -> Iterator[bytes]:
    with zf.open(name) as handle:
        yield from iter(lambda: handle.read(blobs.CHUNK_BYTES), b"")


def _apply_attachments(
    session: Session,
    archive: Archive,
    records_by_key: dict[tuple[str, str], Disposition],
) -> tuple[int, int]:
    """`data/attachments.json` records, each paired with its `media/<sha256>` blob.

    The blob first, the row second. A row whose file failed to land is a broken image in a
    family's journal forever; a blob with no row is invisible and harmless. So a media member
    that is missing from the archive, or that does not hash to its own name, drops the ROW and
    counts a dropped reference — the same treatment `_apply_prompts` gives a prompt pointing at
    an entry that did not come along. A half-archive still imports its words, which is the part
    that cannot be re-taken. A member whose bytes are not on the upload allowlist drops the row
    too.
    """
    root = attachment_root()
    max_bytes = get_settings().max_attachment_bytes
    dropped = 0
    imported = 0
    with zipfile.ZipFile(archive.source) as zf:
        for record in archive.attachments:
            key = key_of("data/attachments.json", record)
            disposition = records_by_key[("attachments", key)]
            if disposition == Disposition.identical:
                continue
            if disposition == Disposition.conflict:
                # Not a memory either; report only, same as a life fact or a prompt.
                logger.info(
                    "Import: attachment %s conflicts locally — kept, archive copy dropped", key
                )
                continue

            sha256 = record["sha256"]
            if sha256 not in archive.media_digests:
                # A `FORMAT_VERSION == 1` archive, or a partial one — neither should fail
                # the import.
                dropped += 1
                logger.warning(
                    "Import: dropped attachment %s — no media member for it in the archive", key
                )
                continue

            # The archive's declared mime is a label; the bytes decide.
            try:
                media, stream = sniff_stream(_stream_member(zf, f"media/{sha256}"))
            except UnsupportedMediaError:
                dropped += 1
                logger.error(
                    "Import: refused attachment %s — media/%s is not a photo or recording",
                    key,
                    sha256,
                )
                continue

            # `put_stream` dedupes internally (a digest already on disk is left alone, never
            # re-written), so landing an already-present blob here is cheap and safe to repeat.
            try:
                ref = blobs.put_stream(root, stream, max_bytes=max_bytes)
            except blobs.BlobError as exc:
                # An empty member, or one that decompresses past `max_bytes` despite a small
                # declared size (reader.py trusts the zip directory's word on media, exactly
                # like the zip-bomb defense for text members — this is where a lie is caught
                # for real). Either way this is one bad file, not a reason to fail every row
                # that came before and after it in the same archive.
                dropped += 1
                logger.error(
                    "Import: dropped attachment %s — media member media/%s could not be "
                    "stored (%s)",
                    key,
                    sha256,
                    exc,
                )
                continue
            if ref.sha256 != sha256:
                # The member's contents do not hash to its own name — a tampered or corrupted
                # archive, not a variation.
                dropped += 1
                logger.error(
                    "Import: refused attachment %s — media member media/%s does not hash to "
                    "its own name",
                    key,
                    sha256,
                )
                continue

            if media.mime != record["mime"]:
                logger.info(
                    "Import: attachment %s declared %s, stored as %s",
                    key,
                    record["mime"],
                    media.mime,
                )
            row = _attachment_row(record, media)
            if disposition == Disposition.new:
                session.execute(sa.insert(Attachment), [row])
            elif disposition == Disposition.updated:
                if session.get(Attachment, key) is None:
                    raise ImportApplyError(f"We couldn't find the local attachment {key}.")
                session.execute(sa.update(Attachment).where(Attachment.id == key).values(**row))
            imported += 1
    logger.info("Import: landed %d attachment(s), dropped %d", imported, dropped)
    return dropped, imported


def _reaction_row(record: dict[str, Any], id_map: dict[str, str]) -> dict[str, Any]:
    """One archive reaction as a `Reaction` kwargs dict.

    `label` is deliberately dropped: it is documentation written *into* the archive (see
    `export/canonical.py::reaction_record`) and is recomputed from `emoji` by the model's own
    property. Reading it back would make the import non-idempotent the day the wording improves.
    """
    return {
        "id": record["id"],
        "entry_id": record["entry_id"],
        "person_id": _remap_person(record["person_id"], id_map),
        "emoji": record["emoji"],
        "rev": record["rev"],
        "created_at": _parse_dt(record["created_at"]),
        "updated_at": _parse_dt(record["updated_at"]),
        "deleted_at": _parse_dt(record["deleted_at"]),
    }


def _apply_reactions(
    session: Session,
    archive: Archive,
    records_by_key: dict[tuple[str, str], Disposition],
    id_map: dict[str, str],
) -> int:
    """`reaction_id.json` carries `rev`, so it is classified like `entries`/`prompts`/
    `life_facts` — but a conflict is reported rather than duplicated, same reasoning as a life
    fact: an emoji is not a memory, so there is no "conflict copy" of one. A reactor who was
    not imported (skipped, or no decision ever named them) drops the row entirely, mirroring
    `_apply_entry_shares`: unlike `LifeFact.suggested_by_person_id`, `Reaction.person_id` is
    NOT NULL, so there is no null-and-keep option here.
    """
    dropped = 0
    for record in archive.reactions:
        key = key_of("data/reactions.json", record)
        disposition = records_by_key[("reactions", key)]
        if disposition == Disposition.identical:
            continue
        if disposition == Disposition.conflict:
            logger.info("Import: reaction %s conflicts locally — kept, archive copy dropped", key)
            continue
        local_person_id = _remap_person(record["person_id"], id_map)
        if local_person_id is None:
            dropped += 1
            logger.info("Import: dropped reaction %s — person not imported", key)
            continue
        row = _reaction_row(record, id_map)
        if disposition == Disposition.new:
            session.execute(sa.insert(Reaction), [row])
        elif disposition == Disposition.updated:
            if session.get(Reaction, key) is None:
                raise ImportApplyError(f"We couldn't find the local reaction {key}.")
            session.execute(sa.update(Reaction).where(Reaction.id == key).values(**row))
    return dropped


def _apply_prompts(
    session: Session,
    archive: Archive,
    records_by_key: dict[tuple[str, str], Disposition],
    id_map: dict[str, str],
) -> None:
    for record in archive.prompts:
        key = key_of("data/prompts.json", record)
        disposition = records_by_key[("prompts", key)]
        if disposition == Disposition.identical:
            continue
        if disposition == Disposition.conflict:
            # A question is not a memory either; report only, same as a life fact.
            logger.info("Import: prompt %s conflicts locally — kept, archive copy dropped", key)
            continue
        row = _prompt_row(session, record, id_map)
        if disposition == Disposition.new:
            session.execute(sa.insert(Prompt), [row])
        elif disposition == Disposition.updated:
            if session.get(Prompt, key) is None:
                raise ImportApplyError(f"We couldn't find the local prompt {key}.")
            session.execute(sa.update(Prompt).where(Prompt.id == key).values(**row))


def _apply_entry_shares(
    session: Session,
    archive: Archive,
    records_by_key: dict[tuple[str, str], Disposition],
    id_map: dict[str, str],
) -> int:
    rows: list[dict[str, Any]] = []
    dropped = 0
    for record in archive.entry_shares:
        key = key_of("data/entry_shares.json", record)
        if records_by_key[("entry_shares", key)] != Disposition.new:
            continue

        if record["person_id"] is not None:
            local_person_id = _remap_person(record["person_id"], id_map)
            if local_person_id is None:
                dropped += 1
                logger.info("Import: dropped entry share %s — person not imported", key)
                continue
            rows.append(
                {
                    "id": record["id"],
                    "entry_id": record["entry_id"],
                    "audience_id": None,
                    "person_id": local_person_id,
                }
            )
            continue

        audience_id = record["audience_id"]
        if session.get(Audience, audience_id) is None:
            dropped += 1
            logger.info("Import: dropped entry share %s — audience not imported", key)
            continue
        rows.append(
            {
                "id": record["id"],
                "entry_id": record["entry_id"],
                "audience_id": audience_id,
                "person_id": None,
            }
        )

    if rows:
        session.execute(sa.insert(EntryShare), rows)
    logger.info("Import: created %d entry share(s), dropped %d", len(rows), dropped)
    return dropped


def apply_plan(
    session: Session,
    archive: Archive,
    plan: ImportPlan,
    decisions: list[PersonDecision],
) -> ImportResult:
    """Write `plan` to the database. Nothing partial ever lands: any failure rolls back
    everything this call wrote, leaving the instance exactly as it was."""
    id_map, skipped, grant_restores = resolve_id_map(plan.people, decisions)
    records_by_key = {
        (record.collection, record.key): record.disposition for record in plan.records
    }

    try:
        created_person_ids = _apply_people(session, archive, decisions)

        journal_key = ("journal", key_of("data/journal.json", archive.journal))
        _apply_journal(session, archive, records_by_key[journal_key], id_map)

        _apply_audiences(session, archive, records_by_key)
        member_dropped, withheld_memberships = _apply_audience_members(
            session, archive, records_by_key, id_map, grant_restores
        )
        restored_grant_person_ids = _apply_grants(
            session, archive, records_by_key, id_map, grant_restores
        )

        _apply_life_facts(session, archive, records_by_key, id_map)
        # `create_conflict_copy` (called from here for an entry conflict) commits its own
        # draft immediately — see the module docstring for why that is accepted rather than
        # wrapped in this transaction.
        conflict_copy_ids, preserved_copy_ids = _apply_entries(session, archive, records_by_key)
        attachment_dropped, imported_blob_count = _apply_attachments(
            session, archive, records_by_key
        )
        _apply_prompts(session, archive, records_by_key, id_map)
        share_dropped = _apply_entry_shares(session, archive, records_by_key, id_map)
        # After `_apply_entries` (the FK requires the entry to exist) and after `_apply_people`
        # (the remapped `person_id` requires the person).
        reaction_dropped = _apply_reactions(session, archive, records_by_key, id_map)

        session.execute(
            text("UPDATE rev_counter SET value = MAX(value, :v) WHERE id = 1"),
            {"v": plan.max_archive_rev},
        )
        session.commit()
    except Exception:
        session.rollback()
        raise

    rev_counter_after = session.execute(
        text("SELECT value FROM rev_counter WHERE id = 1")
    ).scalar_one()

    logger.info(
        "Import applied: journal=%s created_people=%d conflict_copies=%d preserved_copies=%d "
        "withheld_memberships=%d dropped_refs=%d rev_counter=%d",
        archive.journal_id,
        len(created_person_ids),
        len(conflict_copy_ids),
        len(preserved_copy_ids),
        withheld_memberships,
        member_dropped + share_dropped + reaction_dropped + attachment_dropped,
        rev_counter_after,
    )

    return ImportResult(
        applied=plan.counts(),
        conflict_copy_ids=conflict_copy_ids,
        created_person_ids=created_person_ids,
        restored_grant_person_ids=restored_grant_person_ids,
        skipped_person_ids=sorted(skipped),
        dropped_references=member_dropped + share_dropped + reaction_dropped + attachment_dropped,
        imported_blob_count=imported_blob_count,
        rev_counter_after=rev_counter_after,
        preserved_copy_ids=preserved_copy_ids,
        withheld_memberships=withheld_memberships,
    )
