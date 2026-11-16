"""The three places a message enters the queue.

Every producer is safe to call unconditionally and safe to call twice: `enqueue` is a no-op with
no transport configured, and each producer supplies a `dedupe_key` that makes a repeat a lookup
rather than a second email. Callers therefore never guard these — a guard at the call site is a
guard that gets forgotten at the next call site.

The payloads carry ids, never prose. `mail/context.py` re-reads the referenced rows at send
time and decides then whether the mail may still go out.
"""

import logging
from datetime import datetime

from sqlalchemy.orm import Session

from evertold.auth.links import IssuedLink
from evertold.mail import queue
from evertold.mail.prefs import may_send
from evertold.mail.render import KIND_ANSWERED, KIND_ASKED, KIND_DIGEST, KIND_LINK, KIND_NUDGE
from evertold.models import EmailJob, Entry, Journal, Notification, Person, Prompt

logger = logging.getLogger(__name__)


def enqueue_nudge(session: Session, *, journal: Journal, prompt: Prompt) -> EmailJob | None:
    """ "Mary, your Tuesday question is ready." One per offered question, ever.

    The `dedupe_key` is the prompt id alone: a prompt belongs to exactly one journal and
    therefore to exactly one Journaler, so a person id would be redundant. The UNIQUE index on
    `email_job.dedupe_key` is what makes "one nudge per question" a database fact rather than
    a caller's good intention.
    """
    person = session.get(Person, journal.journaler_person_id)
    if person is None or not may_send(person, KIND_NUDGE):
        # An optimisation, not the gate: it only avoids writing rows that would be suppressed
        # anyway. `worker.build_message` re-checks `may_send` at send time and that check is
        # the authoritative one, because a toggle can flip between now and the send. Both
        # must exist.
        return None
    return queue.enqueue(
        session,
        person_id=person.id,
        kind=KIND_NUDGE,
        payload={"prompt_id": prompt.id, "journal_id": journal.id},
        dedupe_key=f"nudge:{prompt.id}",
    )


def enqueue_answered(
    session: Session, *, entry: Entry, notification: Notification
) -> EmailJob | None:
    """ "Mary answered your question." Sent to the asker, if they may still read it.

    Deliberately does **not** check whether the entry is visible to the asker — the same
    reasoning as `notifications/service.py::record_answer`, whose row this mirrors. Visibility
    is re-evaluated by `mail/context.py::_answered_context` at send time, where the answer can
    still change; checking here as well would only add a second, staler copy of that decision.
    """
    person = session.get(Person, notification.person_id)
    if person is None or not may_send(person, KIND_ANSWERED):
        # Same optimisation-not-gate rule as `enqueue_nudge`.
        return None
    return queue.enqueue(
        session,
        person_id=person.id,
        kind=KIND_ANSWERED,
        payload={"entry_id": entry.id, "prompt_id": notification.payload["prompt_id"]},
        # Mirrors the uniqueness `record_answer` already enforces on the in-app row.
        dedupe_key=f"answered:{entry.id}:{notification.person_id}",
    )


def enqueue_asked(session: Session, *, prompt: Prompt, journal: Journal) -> EmailJob | None:
    """ "Ruth has a question for you." Sent to the journal's writer, once per question, ever.

    The `dedupe_key` is the prompt id alone, the same shape `enqueue_nudge` uses and for the
    same reason: a prompt belongs to exactly one journal and therefore to exactly one
    Journaler, so a person id would be redundant. The UNIQUE index on `email_job.dedupe_key`
    is what makes "one email per question" a database fact.

    Prefixed `asked:` rather than reusing `nudge:`: the same prompt can legitimately produce
    both — a family question that later gets offered by the cadence — and they are two
    different things to say.
    """
    person = session.get(Person, journal.journaler_person_id)
    if person is None or not may_send(person, KIND_ASKED):
        # Same optimisation-not-gate rule as `enqueue_nudge`: `worker.build_message` re-checks
        # `may_send` at send time and that check is the authoritative one.
        return None
    return queue.enqueue(
        session,
        person_id=person.id,
        kind=KIND_ASKED,
        payload={"prompt_id": prompt.id, "journal_id": journal.id},
        dedupe_key=f"asked:{prompt.id}",
    )


def enqueue_digest(
    session: Session, *, person: Person, since: datetime, until: datetime, week: str
) -> EmailJob | None:
    """The weekly digest. One per person per ISO week, ever.

    The `dedupe_key` is the week half alone — no `assemble()` call here, and none needed:
    `jobs/digest.py` has already applied the never-empty rule before calling this, so this
    producer's only job is the same one every other producer has, dedupe and gate.
    """
    if not may_send(person, KIND_DIGEST):
        # Same optimisation-not-gate rule as `enqueue_nudge`; `jobs/digest.py`'s own
        # candidate query already filters on `notify_digest`, so this mostly guards the
        # missing-address case.
        return None
    return queue.enqueue(
        session,
        person_id=person.id,
        kind=KIND_DIGEST,
        payload={"since": since.isoformat(), "until": until.isoformat(), "week": week},
        dedupe_key=f"digest:{person.id}:{week}",
    )


def enqueue_link_delivery(
    session: Session, *, person: Person, issued: IssuedLink, journaler_display_name: str
) -> EmailJob | None:
    """Mail a claim or invite link. Phase 6's admin route is the only caller.

    No `may_send` check: link mail is transactional and has no toggle (`TOGGLE_BY_KIND` has no
    entry for `"link"`) — a Steward asked for it by hand, one recipient at a time.

    One delivery per issued link. Re-issuing mints a new `LinkToken`, so "re-send" naturally
    produces a new key and a new mail, while a double-clicked button does not.
    """
    if not issued.emailable:
        raise ValueError("enqueue_link_delivery needs a link issued with emailable=True")
    return queue.enqueue(
        session,
        person_id=person.id,
        kind=KIND_LINK,
        # The raw token is never stored: the payload names the link and the URL is re-derived
        # at send time (`auth/links.py::deliverable_link_url`).
        payload={
            "purpose": issued.token.purpose.value,
            "link_token_id": issued.token.id,
            "journaler": journaler_display_name,
        },
        dedupe_key=f"link:{issued.token.id}",
    )
