"""The single visibility predicate. Every read path composes this one function."""

import sqlalchemy as sa
from sqlalchemy import ColumnElement
from sqlalchemy.orm import Session

from evertold.models import (
    Audience,
    AudienceMember,
    Entry,
    EntryShare,
    EntryStatus,
    Grant,
    Journal,
    Visibility,
)


def visible_entry_filter(person_id: str) -> ColumnElement[bool]:
    """Whether `person_id` may see an entry (ARCHITECTURE.md §Visibility resolution).

    Composable into any `select(Entry)` — list, get, search, sync, export.

    Trash is asymmetric: a viewer never sees a tombstoned entry, while the Journaler still
    does (that is what makes the 30-day restore window usable). So the `deleted_at` check
    sits in the viewer branch only, and callers listing a Journaler's entries still apply
    their own trash filter to decide whether they want the trash view.

    Several rules fall out of the structure rather than being special-cased, which is why
    they cannot be forgotten at a call site:

    - **A Steward cannot read private entries or drafts through this predicate.** There is
      no steward branch at all: `private` has no viewer clause, and drafts are excluded from
      the viewer clause, so only the journaler branch reaches either. This is deliberate per
      ARCHITECTURE for every path that composes this function. `export/scope.py::resolve`
      is a documented, intentional exception scoped to export alone (a Steward's *archive*
      does include them, per ARCHITECTURE §Export/Import) — that carve-out belongs in
      `scope.py`, not here; do not "fix" it by adding a steward branch to this predicate.
    - **Grant role does not affect reads.** `viewer` and `steward` grants read alike; the
      role governs write/admin permissions elsewhere.
    - **A journal with `default_audience_id IS NULL` keeps `standing` entries
      journaler-only** — the audience join simply matches no rows.
    - **A grant alone is never enough.** Audience membership without a grant, and a grant
      without membership or a share, both resolve to invisible.
    """
    is_journaler = (
        sa.select(Journal.id)
        .where(Journal.id == Entry.journal_id, Journal.journaler_person_id == person_id)
        .exists()
    )

    has_grant = (
        sa.select(Grant.journal_id)
        .where(Grant.journal_id == Entry.journal_id, Grant.person_id == person_id)
        .exists()
    )

    # The `Audience.journal_id == Journal.id` leg is a security check, not redundancy:
    # `default_audience_id` is a plain String with no FK (the journal<->audience cycle),
    # so it can name an audience belonging to a *different* journal. Without this leg,
    # that audience's members could read this journal's standing entries.
    in_default_audience = (
        sa.select(AudienceMember.audience_id)
        .select_from(Journal)
        .join(
            Audience,
            sa.and_(Audience.id == Journal.default_audience_id, Audience.journal_id == Journal.id),
        )
        .join(AudienceMember, AudienceMember.audience_id == Audience.id)
        .where(Journal.id == Entry.journal_id, AudienceMember.person_id == person_id)
        .exists()
    )

    shared_directly = (
        sa.select(EntryShare.id)
        .where(EntryShare.entry_id == Entry.id, EntryShare.person_id == person_id)
        .exists()
    )

    # Same guard on the share path: `entry_share.audience_id` is FK'd to `audience.id`
    # but nothing scopes it to the entry's journal, so a share row naming a foreign
    # journal's audience would otherwise expose this entry to that journal's members.
    shared_via_audience = (
        sa.select(EntryShare.id)
        .join(Audience, Audience.id == EntryShare.audience_id)
        .join(AudienceMember, AudienceMember.audience_id == Audience.id)
        .where(
            EntryShare.entry_id == Entry.id,
            AudienceMember.person_id == person_id,
            Audience.journal_id == Entry.journal_id,
        )
        .exists()
    )

    viewer_can_see = sa.and_(
        has_grant,
        Entry.status == EntryStatus.published,
        # Trashed entries belong to the Journaler alone. This lives in the predicate
        # rather than at each call site because a viewer must never reach a trashed entry
        # by *any* path — list, get, search, export, or sync. The Journaler still reaches
        # their own trash through the `is_journaler` branch, which is what makes the
        # 30-day restore window work.
        Entry.deleted_at.is_(None),
        sa.or_(
            sa.and_(Entry.visibility == Visibility.standing, in_default_audience),
            sa.and_(
                Entry.visibility == Visibility.custom,
                sa.or_(shared_directly, shared_via_audience),
            ),
        ),
    )

    return sa.or_(is_journaler, viewer_can_see)


def journals_written_by(session: Session, person_id: str) -> frozenset[str]:
    """Ids of the journals this person writes. Only there may they see life facts rendered
    into question text (BACKLOG #35), or receive sync tombstones for unpublished
    entries (BACKLOG #37, phase 3)."""
    return frozenset(
        session.execute(
            sa.select(Journal.id).where(Journal.journaler_person_id == person_id)
        ).scalars()
    )
