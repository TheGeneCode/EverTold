"""`mail/context.py`: what a queued job is allowed to say by the time it is sent.

This is the no-leak boundary for email. A job payload carries ids, so every builder re-reads
the rows it points at and returns `None` the moment the message stops being deliverable — an
answered question, a revoked grant, an entry gone private. Each suppression case therefore
asserts `None` (and, for the end-to-end one, that the *job* is marked sent rather than dead:
suppression is a correct outcome, not a failure to retry).
"""

from datetime import datetime, timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa
from factories import (
    make_audience,
    make_entry,
    make_grant,
    make_journal,
    make_person,
    make_prompt,
    share_entry,
)
from sqlalchemy.orm import Session

from evertold.mail.context import build_context
from evertold.mail.prefs import derive_unsubscribe_token
from evertold.mail.producers import enqueue_answered, enqueue_nudge
from evertold.mail.render import UnknownEmailKindError
from evertold.mail.worker import run_email_tick
from evertold.models import (
    AudienceMember,
    EmailJob,
    EmailJobStatus,
    Entry,
    EntryStatus,
    Grant,
    Journal,
    Notification,
    Person,
    Prompt,
    PromptState,
    Visibility,
    utcnow,
)
from evertold.notifications import service as notifications_service

# 23:30 UTC on Tuesday 4 August 2026 — already Wednesday in Auckland (UTC+12).
_LATE_TUESDAY_UTC = datetime.fromisoformat("2026-08-04T23:30:00+00:00")
_QUESTION = "What was your first job?"


def _job(person: Person, kind: str, payload: dict) -> EmailJob:
    """An unpersisted job row. `build_context` only reads `kind` and `payload`, so a test
    never has to go through the queue (and therefore never needs a transport)."""
    return EmailJob(person_id=person.id, kind=kind, payload=payload, due_at=utcnow())


def _offered(session: Session, *, timezone: str = "UTC") -> tuple[Person, Journal, Prompt]:
    journaler = make_person(session, name="Mary")
    journaler.email = "mary@example.com"
    session.commit()
    journal = make_journal(session, journaler)
    journal.timezone = timezone
    session.commit()
    prompt = make_prompt(
        session,
        journal,
        state=PromptState.offered,
        offered_at=_LATE_TUESDAY_UTC,
        template_text=_QUESTION,
    )
    return journaler, journal, prompt


def _nudge_context(session: Session, person: Person, prompt: Prompt, journal: Journal):
    return build_context(
        session, _job(person, "nudge", {"prompt_id": prompt.id, "journal_id": journal.id}), person
    )


def _asked_and_answered(
    session: Session,
) -> tuple[Person, Person, Journal, Entry, Notification]:
    """Ruth asked; Mary answered in an entry Ruth's standing audience can read."""
    mary = make_person(session, name="Mary")
    ruth = make_person(session, name="Ruth")
    ruth.email = "ruth@example.com"
    session.commit()
    journal = make_journal(session, mary, title="Mary's journal")
    make_audience(session, journal, [ruth], name="family", default=True)
    make_grant(session, journal, ruth)
    prompt = make_prompt(session, journal, author_person_id=ruth.id, template_text=_QUESTION)
    entry = make_entry(session, journal, title="My first job")
    entry.answered_prompt_id = prompt.id
    session.commit()
    notification = notifications_service.record_answer(session, entry)
    assert notification is not None
    return mary, ruth, journal, entry, notification


def _answered_context(session: Session, person: Person, notification: Notification):
    return build_context(session, _job(person, "answered", dict(notification.payload)), person)


# --- Nudges -----------------------------------------------------------------------------


def test_nudge_context_names_the_journal_weekday(db_session: Session) -> None:
    """The weekday is the journal's own, not the server's: 23:30 UTC on Tuesday is already
    Wednesday morning in Auckland, and the elder reading it would not recognise "Tuesday"."""
    journaler, journal, prompt = _offered(db_session, timezone="Pacific/Auckland")

    context = _nudge_context(db_session, journaler, prompt, journal)

    assert context is not None
    assert context["weekday"] == "Wednesday"
    assert context["question"] == _QUESTION
    assert context["display_name"] == "Mary"


def test_nudge_context_uses_utc_when_the_journal_is_utc(db_session: Session) -> None:
    journaler, journal, prompt = _offered(db_session, timezone="UTC")

    context = _nudge_context(db_session, journaler, prompt, journal)

    assert context is not None
    assert context["weekday"] == "Tuesday"


def test_nudge_context_suppressed_when_already_answered(db_session: Session) -> None:
    journaler, journal, prompt = _offered(db_session)
    prompt.state = PromptState.answered
    db_session.commit()

    assert _nudge_context(db_session, journaler, prompt, journal) is None


def test_nudge_context_suppressed_when_snoozed(db_session: Session) -> None:
    journaler, journal, prompt = _offered(db_session)
    prompt.state = PromptState.snoozed
    db_session.commit()

    assert _nudge_context(db_session, journaler, prompt, journal) is None


def test_nudge_context_suppressed_for_the_wrong_person(db_session: Session) -> None:
    """A nudge is only ever for the journal's own writer — a Viewer must never be told to go
    and answer somebody else's question."""
    _, journal, prompt = _offered(db_session)
    viewer = make_person(db_session, name="Ruth")
    viewer.email = "ruth@example.com"
    db_session.commit()

    assert _nudge_context(db_session, viewer, prompt, journal) is None


def test_nudge_context_suppressed_when_the_prompt_is_gone(db_session: Session) -> None:
    journaler, journal, prompt = _offered(db_session)
    db_session.delete(prompt)
    db_session.commit()

    context = build_context(
        db_session, _job(journaler, "nudge", {"prompt_id": prompt.id}), journaler
    )

    assert context is None


def test_nudge_context_carries_an_unsubscribe_url(db_session: Session) -> None:
    journaler, journal, prompt = _offered(db_session)

    context = _nudge_context(db_session, journaler, prompt, journal)

    assert context is not None
    db_session.refresh(journaler)
    assert journaler.unsubscribe_token_hash is not None
    assert context["unsubscribe_url"].endswith(f"#{derive_unsubscribe_token(journaler.id)}")
    assert "kind=nudge" in context["unsubscribe_url"]


# --- Answered notices -------------------------------------------------------------------


def test_answered_context_names_the_journaler(db_session: Session) -> None:
    _, ruth, _, entry, notification = _asked_and_answered(db_session)

    context = _answered_context(db_session, ruth, notification)

    assert context is not None
    assert context["journaler"] == "Mary"
    assert context["question"] == _QUESTION
    assert context["entry_title"] == "My first job"
    assert context["entry_id"] == entry.id


def test_answered_context_suppressed_when_the_entry_is_private(db_session: Session) -> None:
    _, ruth, _, entry, notification = _asked_and_answered(db_session)
    entry.visibility = Visibility.private
    db_session.commit()

    assert _answered_context(db_session, ruth, notification) is None


def test_answered_context_suppressed_when_the_grant_is_revoked(db_session: Session) -> None:
    _, ruth, journal, _, notification = _asked_and_answered(db_session)
    grant = db_session.get(Grant, {"journal_id": journal.id, "person_id": ruth.id})
    assert grant is not None
    db_session.delete(grant)
    db_session.commit()

    assert _answered_context(db_session, ruth, notification) is None


def test_answered_context_suppressed_when_the_entry_is_trashed(db_session: Session) -> None:
    _, ruth, _, entry, notification = _asked_and_answered(db_session)
    entry.deleted_at = utcnow()
    db_session.commit()

    assert _answered_context(db_session, ruth, notification) is None


def test_answered_context_suppressed_for_a_draft(db_session: Session) -> None:
    _, ruth, _, entry, notification = _asked_and_answered(db_session)
    entry.status = EntryStatus.draft
    db_session.commit()

    assert _answered_context(db_session, ruth, notification) is None


def test_answered_context_survives_a_missing_prompt(db_session: Session) -> None:
    """A question that has since been deleted leaves the answer perfectly readable — the mail
    goes out with an empty question rather than being withheld."""
    _, ruth, _, _, notification = _asked_and_answered(db_session)
    prompt = db_session.get(Prompt, notification.payload["prompt_id"])
    assert prompt is not None
    db_session.delete(prompt)
    db_session.commit()

    context = _answered_context(db_session, ruth, notification)

    assert context is not None
    assert context["question"] == ""


def test_answered_context_names_the_oldest_steward_in_the_footer(db_session: Session) -> None:
    """UX-PRINCIPLES §14: the same person answers "who do I ask?" on every screen and in
    every message, so the footer pins the oldest Steward rather than whoever comes back
    first."""
    first = make_person(db_session, name="Sam", steward=True)
    first.phone = "555-0134"
    db_session.commit()
    make_person(db_session, name="Alex", steward=True)
    _, ruth, _, _, notification = _asked_and_answered(db_session)

    context = _answered_context(db_session, ruth, notification)

    assert context is not None
    assert context["steward"] == "Sam"
    assert context["steward_phone"] == "555-0134"


def test_context_footer_falls_back_without_a_steward(db_session: Session) -> None:
    _, ruth, _, _, notification = _asked_and_answered(db_session)

    context = _answered_context(db_session, ruth, notification)

    assert context is not None
    assert context["steward"] == "the person who set this up"
    assert context["steward_phone"] is None


def test_answered_context_survives_a_payload_with_no_prompt_id_key(db_session: Session) -> None:
    """Distinct from `test_answered_context_survives_a_missing_prompt`: here the key itself is
    absent from the payload (`.get("prompt_id")` returns `None`) rather than present-but-
    pointing-nowhere. Same graceful-degrade outcome via a different branch of the `.get`."""
    _, ruth, _, entry, _ = _asked_and_answered(db_session)

    context = build_context(db_session, _job(ruth, "answered", {"entry_id": entry.id}), ruth)

    assert context is not None
    assert context["question"] == ""


# --- Answered notices: the other visibility legs ------------------------------------------


def _custom_shared_answer(
    db_session: Session,
) -> tuple[Person, Person, Journal, Entry, Notification]:
    """Ruth asked; Mary answered with `custom` visibility and no share yet — the caller
    decides which of the two share mechanisms (direct or via audience) admits Ruth."""
    mary = make_person(db_session, name="Mary")
    ruth = make_person(db_session, name="Ruth")
    ruth.email = "ruth@example.com"
    db_session.commit()
    journal = make_journal(db_session, mary, title="Mary's journal")
    make_grant(db_session, journal, ruth)
    prompt = make_prompt(db_session, journal, author_person_id=ruth.id, template_text=_QUESTION)
    entry = make_entry(db_session, journal, title="My first job", visibility=Visibility.custom)
    entry.answered_prompt_id = prompt.id
    db_session.commit()
    notification = notifications_service.record_answer(db_session, entry)
    assert notification is not None
    return mary, ruth, journal, entry, notification


def test_answered_context_delivered_via_a_direct_entry_share(db_session: Session) -> None:
    """The `shared_directly` leg of `visible_entry_filter`, exercised through the mail path —
    every existing case here only proves the `standing` + default-audience leg."""
    _, ruth, _, entry, notification = _custom_shared_answer(db_session)
    share_entry(db_session, entry, person=ruth)

    context = _answered_context(db_session, ruth, notification)

    assert context is not None
    assert context["entry_id"] == entry.id


def test_answered_context_delivered_via_a_custom_audience_share(db_session: Session) -> None:
    """The `shared_via_audience` leg, exercised through the mail path."""
    _, ruth, journal, entry, notification = _custom_shared_answer(db_session)
    inner_circle = make_audience(db_session, journal, [ruth], name="inner-circle")
    share_entry(db_session, entry, audience=inner_circle)

    context = _answered_context(db_session, ruth, notification)

    assert context is not None
    assert context["entry_id"] == entry.id


def test_answered_context_suppressed_when_the_member_is_removed_from_the_audience(
    db_session: Session,
) -> None:
    """A grant survives while the audience membership that actually admits standing entries
    is pulled out from under it — narrower than revoking the grant outright, and a path the
    existing grant-revocation test does not cover."""
    _, ruth, journal, _, notification = _asked_and_answered(db_session)
    member = db_session.execute(
        sa.select(AudienceMember).where(
            AudienceMember.audience_id == journal.default_audience_id,
            AudienceMember.person_id == ruth.id,
        )
    ).scalar_one()
    db_session.delete(member)
    db_session.commit()

    assert _answered_context(db_session, ruth, notification) is None


def test_answered_context_ignores_a_same_named_audience_in_another_journal(
    db_session: Session,
) -> None:
    """`Audience.journal_id` is a plain FK with no cross-journal scoping of its own —
    `visible_entry_filter` guards it explicitly (see its `shared_via_audience` comment). Prove
    the mail path inherits that guard: a share naming a *different* journal's audience, even
    one containing the same person, must not admit them to this entry."""
    _, ruth, _, entry, notification = _custom_shared_answer(db_session)
    other_journaler = make_person(db_session, name="Nora")
    other_journal = make_journal(db_session, other_journaler, title="Nora's journal")
    foreign_audience = make_audience(db_session, other_journal, [ruth], name="inner-circle")
    share_entry(db_session, entry, audience=foreign_audience)

    assert _answered_context(db_session, ruth, notification) is None


def test_answered_context_journaler_recipient_bypasses_the_draft_and_trash_gate(
    db_session: Session,
) -> None:
    """`visible_entry_filter`'s `is_journaler` branch carries no status or `deleted_at` clause
    at all — only the viewer branch does. `record_answer` never targets the Journaler
    themselves (they cannot ask their own question), so this is only reachable via a crafted
    or buggy job payload — but if one arrives, the Journaler's own draft entry is NOT
    suppressed, unlike every other recipient. Documents the asymmetry; not asserting it should
    be fixed (matches this codebase's flag-not-fix convention for this bug class)."""
    mary = make_person(db_session, name="Mary")
    mary.email = "mary@example.com"
    db_session.commit()
    journal = make_journal(db_session, mary, title="Mary's journal")
    entry = make_entry(db_session, journal, status=EntryStatus.draft, title="Still a draft")
    db_session.commit()

    context = build_context(db_session, _job(mary, "answered", {"entry_id": entry.id}), mary)

    assert context is not None
    assert context["entry_id"] == entry.id


# --- Nudges: timezone edges --------------------------------------------------------------


def test_nudge_context_weekday_at_exact_local_midnight(db_session: Session) -> None:
    """The instant `offered_at` converts to exactly 00:00:00 local time — the boundary where a
    one-second error in either direction would misname the weekday."""
    # 2026-08-05T00:00:00 in Pacific/Auckland (UTC+12) is 2026-08-04T12:00:00 UTC.
    midnight_local = datetime.fromisoformat("2026-08-04T12:00:00+00:00")
    journaler = make_person(db_session, name="Mary")
    journaler.email = "mary@example.com"
    db_session.commit()
    journal = make_journal(db_session, journaler)
    journal.timezone = "Pacific/Auckland"
    db_session.commit()
    prompt = make_prompt(
        db_session,
        journal,
        state=PromptState.offered,
        offered_at=midnight_local,
        template_text=_QUESTION,
    )

    context = _nudge_context(db_session, journaler, prompt, journal)

    assert context is not None
    assert context["weekday"] == "Wednesday"


def test_worker_backs_off_a_nudge_with_an_invalid_journal_timezone(
    mailbox: Path, db_session: Session
) -> None:
    """`_nudge_context` calls `copy.weekday_name`, which raises `ZoneInfoNotFoundError` for an
    invalid IANA zone. Unlike `jobs/cadence.py`, which isolates a bad timezone *before* ever
    offering a question, nothing in the mail path catches this — it surfaces as an ordinary
    per-job failure. The job backs off (pending, one attempt spent, an error recorded) rather
    than being suppressed (settled sent) or dead-lettered outright, answering the handoff's
    open question about which behaviour this path actually has."""
    journaler, journal, prompt = _offered(db_session)
    journal.timezone = "Not/AZone"
    db_session.commit()
    job = enqueue_nudge(db_session, journal=journal, prompt=prompt)
    assert job is not None

    sent, failed = run_email_tick(db_session)

    assert (sent, failed) == (0, 1)
    assert list(mailbox.glob("*.json")) == []
    db_session.refresh(job)
    assert job.status == EmailJobStatus.pending
    assert job.attempts == 1
    assert job.error is not None


# --- Link mail and dispatch --------------------------------------------------------------


def test_link_context_reads_the_payload_and_offers_no_unsubscribe(db_session: Session) -> None:
    person = make_person(db_session, name="Ruth")
    person.email = "ruth@example.com"
    person.notify_nudges = False
    person.notify_answers = False
    db_session.commit()
    payload = {
        "purpose": "invite",
        "claim_url": "https://evertold.example.com/join#tok-1",
        "journaler": "Mary",
    }

    context = build_context(db_session, _job(person, "link", payload), person)

    assert context is not None
    assert context["claim_url"] == payload["claim_url"]
    assert context["purpose"] == "invite"
    # Transactional mail: there is nothing to opt out of, so no unsubscribe link is offered.
    assert "unsubscribe_url" not in context


def test_build_context_rejects_an_unknown_kind(db_session: Session) -> None:
    person = make_person(db_session)

    with pytest.raises(UnknownEmailKindError):
        build_context(db_session, _job(person, "gibberish", {}), person)


def _digest_ready(db_session: Session) -> tuple[Person, Person, Journal, Entry]:
    """Mary wrote something; Ruth holds a grant and sits in the default audience."""
    mary = make_person(db_session, name="Mary")
    ruth = make_person(db_session, name="Ruth")
    ruth.email = "ruth@example.com"
    db_session.commit()
    journal = make_journal(db_session, mary, title="Mary's journal")
    make_audience(db_session, journal, [ruth], name="family", default=True)
    make_grant(db_session, journal, ruth)
    entry = make_entry(db_session, journal, title="My first job")
    return mary, ruth, journal, entry


def _digest_job(person: Person, since: datetime, until: datetime) -> EmailJob:
    payload = {"since": since.isoformat(), "until": until.isoformat(), "week": "2026-W32"}
    return _job(person, "digest", payload)


def test_digest_context_suppresses_when_everything_went_private(db_session: Session) -> None:
    """Not a replay of the sweep: an entry made private between the sweep and the send must
    drop out, and once nothing is left the mail is suppressed rather than sent empty."""
    _, ruth, _, entry = _digest_ready(db_session)
    job = _digest_job(ruth, utcnow() - timedelta(days=7), utcnow() + timedelta(days=1))

    context = build_context(db_session, job, ruth)
    assert context is not None
    assert context["count"] == 1

    entry.visibility = Visibility.private
    db_session.commit()

    assert build_context(db_session, job, ruth) is None


def test_digest_context_reflects_a_new_entry_added_after_queueing(db_session: Session) -> None:
    """Assembly is fresh at send time, not a replay of what the sweep found."""
    mary, ruth, journal, _ = _digest_ready(db_session)
    job = _digest_job(ruth, utcnow() - timedelta(days=7), utcnow() + timedelta(days=1))

    context = build_context(db_session, job, ruth)
    assert context is not None
    assert context["count"] == 1

    make_entry(db_session, journal, title="Published after the sweep queued this job")

    context = build_context(db_session, job, ruth)
    assert context is not None
    assert context["count"] == 2


def test_digest_context_lists_each_item_with_a_url_and_written_on_date(
    db_session: Session,
) -> None:
    mary, ruth, _, entry = _digest_ready(db_session)
    job = _digest_job(ruth, utcnow() - timedelta(days=7), utcnow() + timedelta(days=1))

    context = build_context(db_session, job, ruth)

    assert context is not None
    assert context["journaler"] == "Mary"
    assert len(context["items"]) == 1
    item = context["items"][0]
    assert item["title"] == entry.title
    assert item["url"].endswith(f"/read/{entry.id}")
    assert item["journaler"] == "Mary"
    assert item["written_on"]


def test_digest_context_carries_an_unsubscribe_url(db_session: Session) -> None:
    _, ruth, _, _ = _digest_ready(db_session)
    job = _digest_job(ruth, utcnow() - timedelta(days=7), utcnow() + timedelta(days=1))

    context = build_context(db_session, job, ruth)

    assert context is not None
    db_session.refresh(ruth)
    assert context["unsubscribe_url"].endswith(f"#{derive_unsubscribe_token(ruth.id)}")
    assert "kind=digest" in context["unsubscribe_url"]


# --- The seam, end to end ----------------------------------------------------------------


def test_worker_suppression_marks_the_job_sent_not_dead(mailbox: Path, db_session: Session) -> None:
    """An entry made private between enqueue and send: nothing is written, and the job is
    settled as sent. Dead-lettering it would put a message a family deliberately hid into the
    admin retry queue. (Its counterpart — the entry stays shared and the mail goes out — is
    `test_mail_worker.py::test_worker_sends_answered_end_to_end`.)"""
    _, _, _, entry, notification = _asked_and_answered(db_session)
    job = enqueue_answered(db_session, entry=entry, notification=notification)
    assert job is not None
    entry.visibility = Visibility.private
    db_session.commit()

    sent, failed = run_email_tick(db_session)

    assert (sent, failed) == (1, 0)
    assert list(mailbox.glob("*.json")) == []
    db_session.refresh(job)
    assert job.status == EmailJobStatus.sent
    assert job.error is None
