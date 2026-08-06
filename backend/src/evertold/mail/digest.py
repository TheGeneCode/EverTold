"""What one person can newly read, assembled fresh every time it is asked.

Two rules, and the second one is the reason this module exists rather than a query inline in the
job:

* **Visibility is `visible_entry_filter`, never a re-derivation.** A revoked grant, a narrowed
  audience, a trashed entry, a private override and a draft are all handled by composing the one
  predicate. Nothing here knows what those words mean.
* **Never send an empty digest.** `assemble` returning an empty list means *no mail*, checked both
  when the job is queued and again when it is rendered.

On "new": there is no `published_at` column, so the window is over `updated_at` with
`status == published`. `created_at` would miss an entry drafted three weeks ago and published on
Friday — and since a Viewer cannot see a draft at all, publishing is the moment it became new to
them. The cost is that a revised old memory reappears in a digest, which reads as warmth rather
than as a bug. A real `published_at` is the tidier fix if this ever matters.
"""

from dataclasses import dataclass
from datetime import datetime, time, timedelta

import sqlalchemy as sa
from sqlalchemy.orm import Session

from evertold.config import get_settings
from evertold.journals.visibility import visible_entry_filter
from evertold.models import Entry, EntryStatus, Journal


@dataclass(frozen=True)
class DigestItem:
    entry_id: str
    title: str | None
    journal_id: str
    journaler_display_name: str
    updated_at: datetime


def assemble(
    session: Session,
    person_id: str,
    *,
    since: datetime,
    until: datetime,
    limit: int | None = None,
) -> list[DigestItem]:
    """What `person_id` may newly read in `(since, until]`, newest first.

    Half-open window (`>` since, `<=` until) so consecutive weeks neither double-count nor
    drop an entry landing exactly on the boundary.
    """
    # No SQL LIMIT: the own-journal exclusion below runs as a Python post-pass, so capping in
    # SQL first could let a reader's own recent posts fill the page and silently push a real,
    # visible entry out of the digest. `digest_max_items` is "a cap, not pagination" (see
    # config.py), so fetching the whole window and trimming after the post-pass is the correct
    # order — the window is one week of one family's writing, not an unbounded table scan.
    query = (
        sa.select(Entry)
        .where(
            visible_entry_filter(person_id),
            Entry.status == EntryStatus.published,
            Entry.deleted_at.is_(None),
            Entry.updated_at > since,
            Entry.updated_at <= until,
        )
        .order_by(Entry.updated_at.desc(), Entry.id.desc())
    )
    entries = list(session.execute(query).scalars())
    if not entries:
        return []

    # Resolved in a second query rather than joined into the select above: `visible_entry_filter`'s
    # subqueries reference `Journal` internally, and adding it to this query's FROM makes
    # SQLAlchemy auto-correlate them to the outer copy, which quietly *widens* the
    # audience-membership check instead of erroring. Same trap `notifications/service.py::list_for`
    # documents.
    journals = {
        journal.id: journal
        for journal in session.execute(
            sa.select(Journal).where(Journal.id.in_({entry.journal_id for entry in entries}))
        ).scalars()
    }

    cap = limit or get_settings().digest_max_items
    items = []
    for entry in entries:
        if len(items) >= cap:
            break
        journal = journals[entry.journal_id]
        # A Journaler who also reads a sibling's journal must not be digested their own
        # writing. Done here rather than in the SQL, where it would need the `Journal` join
        # this query deliberately avoids.
        if journal.journaler_person_id == person_id:
            continue
        items.append(
            DigestItem(
                entry_id=entry.id,
                title=entry.title,
                journal_id=entry.journal_id,
                journaler_display_name=journal.journaler_display_name,
                updated_at=entry.updated_at,
            )
        )
    return items


def window_for(now_local: datetime, *, weekday: int, hour: int) -> tuple[datetime, datetime]:
    """(since, until) for the ISO week containing `now_local`.

    `until` is this week's scheduled moment — weekday at hour, in the caller's local zone —
    and `since` is seven days before it. Returns aware datetimes in `now_local`'s zone; the
    caller converts to UTC before querying.
    """
    days_back = (now_local.weekday() - weekday) % 7
    moment_date = now_local.date() - timedelta(days=days_back)
    until_local = datetime.combine(moment_date, time(hour=hour), tzinfo=now_local.tzinfo)
    since_local = until_local - timedelta(days=7)
    return since_local, until_local


def week_key(moment_local: datetime) -> str:
    """`"2026-W32"` from `isocalendar()`. The dedupe key's week half.

    Uses the ISO year, not `.year`: the last days of December can fall in week 1 of the
    following ISO year, and using the calendar year there would collide two different weeks
    onto one key and silently drop a digest.
    """
    iso_year, iso_week, _ = moment_local.isocalendar()
    return f"{iso_year}-W{iso_week:02d}"
