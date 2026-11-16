"""Is every record an archive carries bound to the archive's own journal? (BACKLOG #29.)

An archive names one journal (`archive.journal_id`), but nothing in its format stops a record
inside it from claiming — or pointing at, or sharing an id with — a row of some *other* journal
on this instance. A Viewer-edited archive applied by a Steward could then write across journals:
overwrite another journal's entry by id, hang an attachment on it, or join someone to another
journal's audience. `assert_bound_to_journal` refuses all of that before anything is classified,
by three rules run in order:

1. **Claimed journal** — every record that names a journal names this one.
2. **Same-id local rows** — every archive id that already exists locally belongs to this journal.
3. **Parent references** — every reference resolves into the archive itself, or to a local row
   of this journal, or to nothing at all. A reference that exists nowhere is left to apply's
   dangling-reference handling; only one that resolves to *another* journal is refused.
"""

import logging
from collections.abc import Callable, Iterable, Iterator
from itertools import batched
from typing import Any, NoReturn

import sqlalchemy as sa
from sqlalchemy.orm import Session

from evertold.importer.people import ImportPlanError
from evertold.importer.reader import Archive, key_of
from evertold.models import Attachment, Audience, Entry, EntryShare, LifeFact, Prompt, Reaction

logger = logging.getLogger(__name__)

__all__ = ["assert_bound_to_journal"]

_MISMATCH = "That archive contains records that belong to a different journal."

#: SQLite's bound-variable ceiling is 999 on older builds; stay well under it.
_CHUNK = 500

#: `chunk of ids -> SELECT (id, journal_id)` for one table.
StmtFactory = Callable[[list[str]], sa.Select[tuple[str, str]]]

DirectModel = type[Entry] | type[Prompt] | type[LifeFact] | type[Audience]
EntryChildModel = type[Attachment] | type[Reaction] | type[EntryShare]


def _direct(model: DirectModel) -> StmtFactory:
    """Rows that carry their own `journal_id`."""
    return lambda chunk: sa.select(model.id, model.journal_id).where(model.id.in_(chunk))


def _via_entry(model: EntryChildModel) -> StmtFactory:
    """Rows bound to a journal only through the entry they hang off."""
    return lambda chunk: (
        sa.select(model.id, Entry.journal_id)
        .join(Entry, model.entry_id == Entry.id)
        .where(model.id.in_(chunk))
    )


#: Collections whose records name their journal outright (rule 1).
_CLAIMING = ("entries", "prompts", "life_facts", "audiences", "grants")

#: Archive collection -> how to find the local journal of a row with the same id (rule 2).
#: `grants`/`audience_members` are composite-keyed under their parent, so rules 1 and 3 cover
#: them.
_LOCAL_ROWS: tuple[tuple[str, StmtFactory], ...] = (
    ("entries", _direct(Entry)),
    ("prompts", _direct(Prompt)),
    ("life_facts", _direct(LifeFact)),
    ("audiences", _direct(Audience)),
    ("attachments", _via_entry(Attachment)),
    ("reactions", _via_entry(Reaction)),
    ("entry_shares", _via_entry(EntryShare)),
)

#: Parent table, the archive collection holding its own records, and every
#: `(collection, field)` that references it (rule 3). Mirrors the models' foreign keys — a new
#: reference column must be added here or it becomes an unchecked cross-journal path.
_REFERENCES: tuple[tuple[DirectModel, str, tuple[tuple[str, str], ...]], ...] = (
    (
        Entry,
        "entries",
        (
            ("attachments", "entry_id"),
            ("reactions", "entry_id"),
            ("entry_shares", "entry_id"),
            ("entries", "conflict_of_entry_id"),
            ("prompts", "about_entry_id"),
        ),
    ),
    (Prompt, "prompts", (("entries", "answered_prompt_id"), ("prompts", "parent_prompt_id"))),
    (LifeFact, "life_facts", (("prompts", "source_fact_id"),)),
    (Audience, "audiences", (("audience_members", "audience_id"), ("entry_shares", "audience_id"))),
)


def _refuse(member: str, key: object, foreign_journal_id: object) -> NoReturn:
    # Every value here is archive-supplied: repr + truncate so a crafted id can neither forge
    # a log line nor flood one.
    logger.warning(
        "Import refused: %s %.80r is bound to journal %.80r, not the archive's",
        member,
        key,
        foreign_journal_id,
    )
    raise ImportPlanError(_MISMATCH)


def _chunks(ids: Iterable[str], size: int = _CHUNK) -> Iterator[list[str]]:
    for batch in batched(ids, size, strict=False):
        yield list(batch)


def _foreign(
    session: Session, stmt_factory: StmtFactory, ids: Iterable[str], journal_id: str
) -> tuple[str, str] | None:
    """The first local `(id, journal_id)` among `ids` whose journal is not `journal_id`."""
    for chunk in _chunks(sorted(ids)):
        for row_id, row_journal_id in session.execute(stmt_factory(chunk)):
            if row_journal_id != journal_id:
                return row_id, row_journal_id
    return None


def _records(archive: Archive, collection: str) -> list[dict[str, Any]]:
    return getattr(archive, collection)


def _check_claimed(archive: Archive) -> None:
    journal_id = archive.journal_id
    # The manifest's journal id is what the reader validates; `data/journal.json` carries its
    # own, which apply inserts from, so the two must agree.
    if archive.journal.get("id") != journal_id:
        _refuse("journal", "id", archive.journal.get("id"))
    for collection in _CLAIMING:
        for record in _records(archive, collection):
            if record.get("journal_id") != journal_id:
                key = key_of(f"data/{collection}.json", record)
                _refuse(collection, key, record.get("journal_id"))


def _check_local_rows(session: Session, archive: Archive) -> None:
    for collection, stmt_factory in _LOCAL_ROWS:
        ids = {record["id"] for record in _records(archive, collection)}
        foreign = _foreign(session, stmt_factory, ids, archive.journal_id)
        if foreign is not None:
            _refuse(collection, *foreign)


def _check_references(session: Session, archive: Archive) -> None:
    for model, own_collection, ref_fields in _REFERENCES:
        own_ids = {record["id"] for record in _records(archive, own_collection)}
        # ref id -> where it was first seen, for the log line.
        refs: dict[str, str] = {}
        for collection, field in ref_fields:
            for record in _records(archive, collection):
                value = record.get(field)
                if isinstance(value, str):
                    refs.setdefault(value, f"{collection}.{field}")
        if model is Audience:
            default_audience_id = archive.journal.get("default_audience_id")
            if isinstance(default_audience_id, str):
                refs.setdefault(default_audience_id, "journal.default_audience_id")

        external = refs.keys() - own_ids
        foreign = _foreign(session, _direct(model), external, archive.journal_id)
        if foreign is not None:
            _refuse(refs[foreign[0]], *foreign)


def assert_bound_to_journal(session: Session, archive: Archive) -> None:
    """Refuse an archive any of whose records — directly, through a parent reference, or
    through the local row of the same id it would overwrite — belongs to a journal other
    than `archive.journal_id`. BACKLOG #29. Logs (WARNING) the member, key and the
    offending journal id before raising; the raised message is the fixed `_MISMATCH`."""
    _check_claimed(archive)
    _check_local_rows(session, archive)
    _check_references(session, archive)
