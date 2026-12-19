"""Turn entry rows into `EntryOut` for one caller. The only place share targets are disclosed.

Share targets (`EntryOut.audience_ids` / `person_ids`) are writer-only. Every router that
returns entries calls through here, so the "does this caller write this journal" rule lives once.
"""

from collections.abc import Sequence

from sqlalchemy.orm import Session

from evertold.api.schemas import EntryOut
from evertold.journals.service import share_targets_for
from evertold.journals.visibility import journals_written_by
from evertold.models import Entry


def entries_out(
    session: Session, entries: Sequence[Entry], *, own: frozenset[str]
) -> list[EntryOut]:
    """Serialise `entries`, attaching share targets only to those in a journal in `own`.

    `own` is `journals_written_by(session, caller_id)`; sync already computes it. One share
    query covers the whole batch, and none runs when the caller writes none of these journals.
    """
    written = [entry.id for entry in entries if entry.journal_id in own]
    targets = share_targets_for(session, written)
    return [EntryOut.for_reader(entry, shares=targets.get(entry.id)) for entry in entries]


def entry_out(session: Session, person_id: str, entry: Entry) -> EntryOut:
    """`entries_out` for a single entry, looking up the caller's written journals itself."""
    return entries_out(session, [entry], own=journals_written_by(session, person_id))[0]
