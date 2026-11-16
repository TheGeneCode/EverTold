"""What a queued job actually says — decided now, not when it was queued.

Every builder here re-reads the rows the job points at and may return `None`, which the worker
reads as "don't send this, and don't treat that as a failure". A job is a note that something
happened; whether it may still be delivered is this module's decision, made at send time.

That is the same rule `notifications/service.py` states for in-app rows, and it is why the
answered-notice builder composes `visible_entry_filter` rather than re-deriving visibility: a
grant revoked, an audience narrowed, an entry trashed or returned to draft each make the mail
silently stop being sendable, with nothing to clean up and no cache to invalidate.

Two things a job payload therefore never carries: prose (an entry made private at 9:01 would
otherwise still be quoted in the mail sent at 9:05), and the action URL — `render.py` derives
that from the ids below via its own `_ACTION_URLS`, so setting `action_url` here would be
silently overwritten.
"""

import logging
from collections.abc import Callable
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import sqlalchemy as sa
from sqlalchemy.orm import Session

from evertold.auth.links import deliverable_link_url
from evertold.config import get_settings
from evertold.journals.visibility import visible_entry_filter
from evertold.mail import copy, links
from evertold.mail.digest import assemble
from evertold.mail.prefs import ensure_unsubscribe_token
from evertold.mail.render import (
    KIND_ANSWERED,
    KIND_ASKED,
    KIND_DIGEST,
    KIND_LINK,
    KIND_NUDGE,
    UnknownEmailKindError,
)
from evertold.models import EmailJob, Entry, Journal, Person, Prompt, PromptState
from evertold.people import service as people_service

logger = logging.getLogger(__name__)


def _footer_context(
    session: Session, job: EmailJob, person: Person, *, unsubscribable: bool = True
) -> dict[str, Any]:
    """The keys `base.html.j2` / `base.txt.j2` need on every kind of mail.

    `unsubscribable=False` is link mail: it is transactional, has no toggle to offer, and its
    templates override the footer block away entirely (see `mail/prefs.py::may_send`).
    """
    steward_name, steward_phone = people_service.help_contact(session)
    context: dict[str, Any] = {
        "display_name": person.display_name,
        "steward": steward_name,
        "steward_phone": steward_phone,
    }
    if unsubscribable:
        # Minted lazily and then stable, so an unsubscribe link still works in an email
        # opened weeks later. Race-safe, so two builders in one tick agree on one token.
        raw_token = ensure_unsubscribe_token(session, person)
        context["unsubscribe_url"] = links.unsubscribe_url(raw_token, job.kind)
    return context


def _nudge_context(session: Session, job: EmailJob, person: Person) -> dict[str, Any] | None:
    """ "Mary, your Tuesday question is ready" — only while the question is still on offer.

    Nudging about a question that is no longer in front of them (already answered, skipped,
    snoozed or retired) is worse than silence, so any state but `offered` suppresses.
    """
    prompt = session.get(Prompt, job.payload["prompt_id"])
    if prompt is None or prompt.state is not PromptState.offered:
        return None
    # `prompt.journal_id`, not `payload["journal_id"]`: the payload's copy is there for a
    # human reading the queue, the row is what decides.
    journal = session.get(Journal, prompt.journal_id)
    if journal is None or person.id != journal.journaler_person_id:
        # A nudge is only ever for the journal's own writer.
        return None
    if prompt.offered_at is None:
        # An `offered` prompt without an `offered_at` is a bug upstream, but a missing
        # weekday is not worth failing a job over — say nothing and log it.
        logger.warning("Nudge job %s: prompt %s is offered with no offered_at", job.id, prompt.id)
        return None
    # `UTCDateTime` attaches UTC on the way out. Assert rather than assume: a naive value
    # would silently pick the wrong weekday for every journal east of UTC.
    assert prompt.offered_at.tzinfo is not None, "prompt.offered_at must be timezone-aware"

    # An invalid `journal.timezone` raises out of `weekday_name` and *fails* the job (backoff,
    # then dead-letter) rather than suppressing it. That asymmetry is deliberate: every other
    # `None` above is a legitimate "this may no longer be said", while a timezone that is not
    # a real zone is a corrupt row a Steward should see in the dead-letter queue and fix.
    # `jobs/cadence.py` isolates the same bad row so the sweep survives; here there is nothing
    # to protect, so it is allowed to surface.

    context = _footer_context(session, job, person)
    context.update(
        {
            "question": prompt.rendered_text,
            "weekday": copy.weekday_name(prompt.offered_at, journal.timezone),
            "prompt_id": prompt.id,
        }
    )
    return context


def _answered_context(session: Session, job: EmailJob, person: Person) -> dict[str, Any] | None:
    """ "Mary answered your question" — only if the asker may still read the answer.

    The whole suppression rule is the `visible_entry_filter` leg below: a revoked grant, a
    narrowed audience, a trashed entry and one returned to draft are all handled without this
    module knowing they exist.

    One asymmetry inherited from that predicate: its `is_journaler` branch has no draft or
    trash check (that is what makes the 30-day restore window usable), so a job addressed to
    the journal's own writer would pass even for a draft. No producer can build one —
    `record_answer` never notifies a Journaler about their own question — so this is a
    property to know about, not a hole to plug here; plugging it would mean re-deriving
    visibility, which is exactly what this module refuses to do.
    """
    entry = session.execute(
        sa.select(Entry).where(
            Entry.id == job.payload["entry_id"],
            visible_entry_filter(person.id),
        )
    ).scalar_one_or_none()
    if entry is None:
        return None

    # `Journal` is resolved in a second query rather than joined into the select above: the
    # predicate's own subqueries reference `Journal` internally, and adding it to that
    # query's FROM makes SQLAlchemy auto-correlate those references to the outer copy,
    # breaking the audience-membership subquery. `notifications/service.py::list_for` and
    # `prompts/service.py::list_asks` compose the predicate the same way for the same reason.
    journal = session.get(Journal, entry.journal_id)
    if journal is None:
        return None

    prompt_id = job.payload.get("prompt_id")
    prompt = session.get(Prompt, prompt_id) if prompt_id else None

    context = _footer_context(session, job, person)
    context.update(
        {
            "journaler": journal.journaler_display_name,
            # A missing question is not a reason to withhold the answer.
            "question": prompt.rendered_text if prompt is not None else "",
            "entry_title": entry.title,
            "entry_id": entry.id,
        }
    )
    return context


#: The prompt states an `asked` notice is still true for — mirrors
#: `notifications/service.py::_WAITING_STATES` (kept as its own copy rather than an import:
#: `notifications.service` imports `mail.producers`, so importing back from it here would be a
#: circular dependency between the two packages). `snoozed` counts as waiting: the elder pushed
#: the question back, they did not dismiss it.
_ASKED_WAITING_STATES = (PromptState.pile, PromptState.offered, PromptState.snoozed)


def _asked_context(session: Session, job: EmailJob, person: Person) -> dict[str, Any] | None:
    """ "Ruth has a question for you" — only while the question is still waiting.

    The mirror of `_nudge_context`'s rule, and of `notifications/service.py::_asked_views`'
    read-time check: a question the elder has already answered, skipped or retired must not
    produce mail telling them one is waiting. Telling somebody about work they have already
    done is worse than silence.

    `prompt.journal_id`, not `payload["journal_id"]`: the payload's copy is there for a human
    reading the queue, the row is what decides — the same rule `_nudge_context` states.
    """
    prompt = session.get(Prompt, job.payload["prompt_id"])
    if prompt is None or prompt.deleted_at is not None:
        return None
    if prompt.state not in _ASKED_WAITING_STATES:
        return None
    journal = session.get(Journal, prompt.journal_id)
    if journal is None or person.id != journal.journaler_person_id:
        # This mail is only ever for the journal's own writer.
        return None
    asker = session.get(Person, prompt.author_person_id) if prompt.author_person_id else None
    if asker is None:
        # A question with no author is a reservoir draw; nothing to attribute and nobody
        # waiting on an answer. Suppress rather than send an unattributed message.
        return None

    context = _footer_context(session, job, person)
    context.update(
        {
            "asker": asker.display_name,
            "question": prompt.rendered_text,
            "prompt_id": prompt.id,
        }
    )
    return context


def _link_context(session: Session, job: EmailJob, person: Person) -> dict[str, Any] | None:
    """A claim, invite or reset link, composed by the Steward's own action (or `/forgot`).

    The payload names the link (`link_token_id`); the URL is re-derived here, never stored
    (`auth/links.py::deliverable_link_url`). `None` — used, expired, re-issued, or a lost
    link secret — makes the worker mark the job sent: suppression, not failure. No toggle may
    suppress it (`may_send` has no entry for `"link"`).
    """
    url = deliverable_link_url(session, job.payload.get("link_token_id"))
    if url is None:
        return None
    context = _footer_context(session, job, person, unsubscribable=False)
    context.update(
        {
            "purpose": job.payload["purpose"],
            "claim_url": url,
            "journaler": job.payload["journaler"],
        }
    )
    return context


def _written_on(when: datetime, tz: ZoneInfo) -> str:
    """`"5 August 2026"` in the instance timezone — a UTC date shown to a family in Auckland
    is off by a day for half the day. `"%-d %B %Y"` is not portable on Windows, hence the
    manual join."""
    local = when.astimezone(tz)
    return f"{local.day} {local:%B %Y}"


def _digest_context(session: Session, job: EmailJob, person: Person) -> dict[str, Any] | None:
    """Re-assemble the digest at send time.

    Not a replay of what the sweep found: an entry made private between Sunday's sweep and
    Sunday's send must not appear, and if *everything* in the window has gone, the mail is
    suppressed rather than sent empty. The never-empty rule holds at both ends.
    """
    since = datetime.fromisoformat(job.payload["since"])
    until = datetime.fromisoformat(job.payload["until"])
    items = assemble(session, person.id, since=since, until=until)
    if not items:
        return None

    tz = ZoneInfo(get_settings().instance_timezone)
    context = _footer_context(session, job, person)
    context.update(
        {
            "count": len(items),
            "journaler": items[0].journaler_display_name,
            "items": [
                {
                    "title": item.title,
                    "url": links.entry_url(item.entry_id),
                    "journaler": item.journaler_display_name,
                    "written_on": _written_on(item.updated_at, tz),
                }
                for item in items
            ],
        }
    )
    return context


#: One builder per kind. A kind that is not here is a bug, not a suppression — see
#: `build_context`.
_BUILDERS: dict[str, Callable[[Session, EmailJob, Person], dict[str, Any] | None]] = {
    KIND_NUDGE: _nudge_context,
    KIND_ANSWERED: _answered_context,
    KIND_ASKED: _asked_context,
    KIND_LINK: _link_context,
    KIND_DIGEST: _digest_context,
}


def build_context(session: Session, job: EmailJob, person: Person) -> dict[str, Any] | None:
    """The render context for one job, or `None` if it may no longer be delivered.

    Raises `UnknownEmailKindError` for a kind with no builder — the worker dead-letters that
    into the admin queue, visibly, rather than dropping the message on the floor.
    """
    builder = _BUILDERS.get(job.kind)
    if builder is None:
        raise UnknownEmailKindError(f"no email context builder registered for kind {job.kind!r}")
    return builder(session, job, person)
