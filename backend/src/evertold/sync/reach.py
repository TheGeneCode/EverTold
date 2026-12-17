"""Reach: which journals a person can get to, and the marker that tells a client its mirror
predates a change to what that person may read.

Grants, group memberships and a journal's default group decide visibility
(`journals/visibility.py::visible_entry_filter`) without living on any synced row, so a change
to them moves no `rev` and `pull` — which pages by `rev` — never tells the affected client.
Re-stamping the affected entries was rejected: it cannot reach a person whose grant was revoked
(their journal leaves the sweep), and moving an entry's `rev` turns a Journaler's queued offline
edit into a conflict copy (`sync/service.py::_apply_one`). So the *person* is marked instead,
and their opted-in client restarts its pull from 0 — a sweep that already sends every row they
may now read and tombstones every published row they no longer may.
"""

from collections.abc import Iterable

import sqlalchemy as sa
from sqlalchemy.orm import Session

from evertold.models import Audience, AudienceMember, EntryShare, Grant, Journal, Person
from evertold.sync.revision import next_rev


def reachable_journals_select(person_id: str) -> sa.Select[str]:
    """Journals the caller writes or holds a grant on.

    Scoping the pull sweep to these keeps a tombstone from ever naming a row in a journal
    the caller has no relationship with — the id itself would otherwise be a (small) leak.
    """
    return (
        sa.select(Journal.id)
        .outerjoin(Grant, sa.and_(Grant.journal_id == Journal.id, Grant.person_id == person_id))
        .where(sa.or_(Journal.journaler_person_id == person_id, Grant.person_id == person_id))
    )


def reachable_journal_ids(session: Session, person_id: str) -> list[str]:
    """`reachable_journals_select` materialized: sorted, de-duplicated journal ids."""
    return sorted(set(session.execute(reachable_journals_select(person_id)).scalars()))


def mark_reach_changed(session: Session, person_ids: Iterable[str]) -> None:
    """Stamp `resync_rev` on every named person with one freshly drawn rev.

    One rev for the whole batch. No commit: the caller's transaction owns it, so the marker
    commits or rolls back together with the membership change that caused it. An empty batch
    draws no rev at all.
    """
    ids = sorted(set(person_ids))
    if not ids:
        return
    rev = next_rev(session)
    session.execute(sa.update(Person).where(Person.id.in_(ids)).values(resync_rev=rev))


def audience_reaches_entries(session: Session, audience: Audience) -> bool:
    """Whether membership of this group decides who may read any entry.

    True when it is its journal's default group (standing access to every `standing` entry)
    or some `EntryShare` names it. A group that is neither reaches no entry, so changing its
    membership resyncs nobody.
    """
    journal = session.get(Journal, audience.journal_id)
    if journal is not None and journal.default_audience_id == audience.id:
        return True
    shared = session.execute(
        sa.select(EntryShare.id).where(EntryShare.audience_id == audience.id).limit(1)
    ).first()
    return shared is not None


def audience_member_person_ids(session: Session, audience_id: str) -> list[str]:
    """Every member of the group, removed people included.

    Unlike `people/service.py::audience_member_ids`, which hides removed people for the roster
    screen: a removed person still holds a mirror that may need to resync.
    """
    return list(
        session.execute(
            sa.select(AudienceMember.person_id).where(AudienceMember.audience_id == audience_id)
        ).scalars()
    )


def resync_rev_of(session: Session, person_id: str) -> int:
    """The rev at which this person's reach last changed (0 = never)."""
    return session.execute(sa.select(Person.resync_rev).where(Person.id == person_id)).scalar_one()
