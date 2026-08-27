"""In-app notifications: the family bell, and the no-leak rule that governs it.

Two invariants carry this phase and get the most tests. First, a notification row is written
eagerly the moment an entry *could* become readable (`publish_entry` / `set_visibility`), but
`list_for` re-resolves the referenced entry through `visible_entry_filter` on every read — so a
private answer, a narrowed audience, a revoked grant, or a trashed entry makes an already-written
row silently stop being served, with no cleanup pass. Each no-leak case therefore asserts the
*absence* of the entry id and title from the response body, not merely an empty list. Second,
row creation is idempotent on (person, kind, entry): publishing twice, or narrowing then
re-widening, must leave exactly one row — asserted against the `notification` table directly.
"""

import threading
from dataclasses import dataclass
from pathlib import Path

import sqlalchemy as sa
from factories import (
    login_as,
    make_audience,
    make_entry,
    make_grant,
    make_journal,
    make_person,
    make_prompt,
    make_reservoir_prompt,
    share_entry,
)
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from evertold import db as db_module
from evertold.journals import service as journals_service
from evertold.models import (
    EmailJob,
    Entry,
    EntryStatus,
    Grant,
    GrantRole,
    Journal,
    Notification,
    Person,
    PromptSource,
    Visibility,
)
from evertold.notifications import service as notifications_service


@dataclass
class Family:
    """Mary writes; Ruth is a granted viewer in the standing audience; Eve is a stranger."""

    mary: Person
    ruth: Person
    eve: Person
    journal_id: str


def _family(session: Session) -> Family:
    mary = make_person(session, name="Mary")
    ruth = make_person(session, name="Ruth")
    eve = make_person(session, name="Eve")
    journal = make_journal(session, mary, title="Mary's journal")
    make_audience(session, journal, [ruth], name="family", default=True)
    make_grant(session, journal, ruth, role=GrantRole.viewer)
    return Family(mary=mary, ruth=ruth, eve=eve, journal_id=journal.id)


def _journal(session: Session, journal_id: str) -> Journal:
    journal = session.get(Journal, journal_id)
    assert journal is not None
    return journal


def _authored_prompt(session: Session, fam: Family, *, author: Person) -> str:
    """A custom prompt in Mary's journal, authored by `author` — the thing an answer answers."""
    prompt = make_prompt(session, _journal(session, fam.journal_id), author_person_id=author.id)
    return prompt.id


def _answer(
    session: Session,
    fam: Family,
    prompt_id: str,
    *,
    visibility: Visibility = Visibility.standing,
    title: str | None = "Mary's answer",
    publish: bool = True,
) -> Entry:
    """Mary writes an entry answering `prompt_id` and (by default) publishes it.

    Publishing is what fires `record_answer`; a draft answer never rings a bell.
    """
    entry = make_entry(
        session,
        _journal(session, fam.journal_id),
        status=EntryStatus.draft,
        visibility=visibility,
        title=title,
    )
    entry.answered_prompt_id = prompt_id
    session.commit()
    if publish:
        journals_service.publish_entry(session, fam.mary.id, entry.id)
    return entry


def _rows_for(session: Session, person_id: str) -> list[Notification]:
    session.expire_all()
    return list(
        session.execute(select(Notification).where(Notification.person_id == person_id)).scalars()
    )


# --- Delivery ---------------------------------------------------------------------------


def test_answered_followup_notifies_the_asker(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    prompt_id = _authored_prompt(app_db, fam, author=fam.ruth)
    entry = _answer(app_db, fam, prompt_id, title="Our wedding")
    login_as(client, app_db, fam.ruth)

    response = client.get("/api/notifications")

    assert response.status_code == 200
    items = response.json()["items"]
    assert len(items) == 1
    assert items[0]["kind"] == "answered"
    assert items[0]["entry_id"] == entry.id
    assert items[0]["entry_title"] == "Our wedding"
    assert items[0]["journal_id"] == fam.journal_id
    assert items[0]["journaler_display_name"] == "Mary"
    assert items[0]["prompt_id"] == prompt_id
    assert items[0]["read_at"] is None


def test_private_answer_never_reaches_the_asker(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    prompt_id = _authored_prompt(app_db, fam, author=fam.ruth)
    entry = _answer(
        app_db, fam, prompt_id, visibility=Visibility.private, title="the-secret-answer-title"
    )
    login_as(client, app_db, fam.ruth)

    response = client.get("/api/notifications")

    assert response.json()["items"] == []
    # The read gate is what does the work: the row exists, it just does not match the query.
    assert len(_rows_for(app_db, fam.ruth.id)) == 1
    assert entry.id not in response.text
    assert "the-secret-answer-title" not in response.text


def test_custom_share_excluding_the_asker_is_silent(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    make_grant(app_db, _journal(app_db, fam.journal_id), fam.eve, role=GrantRole.viewer)
    prompt_id = _authored_prompt(app_db, fam, author=fam.ruth)
    entry = _answer(
        app_db, fam, prompt_id, visibility=Visibility.custom, title="shared-with-eve-only"
    )
    share_entry(app_db, entry, person=fam.eve)

    login_as(client, app_db, fam.ruth)
    ruth_response = client.get("/api/notifications")
    assert ruth_response.json()["items"] == []
    assert entry.id not in ruth_response.text
    assert "shared-with-eve-only" not in ruth_response.text

    # Eve can see the entry, but she never asked, so she has no notification either.
    login_as(client, app_db, fam.eve)
    assert client.get("/api/notifications").json()["items"] == []


def test_widening_visibility_later_delivers_it(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    prompt_id = _authored_prompt(app_db, fam, author=fam.ruth)
    entry = _answer(app_db, fam, prompt_id, visibility=Visibility.private)
    login_as(client, app_db, fam.ruth)
    assert client.get("/api/notifications").json()["items"] == []

    journals_service.set_visibility(app_db, fam.mary.id, entry.id, visibility=Visibility.standing)

    items = client.get("/api/notifications").json()["items"]
    assert len(items) == 1
    assert items[0]["entry_id"] == entry.id


def test_narrowing_visibility_later_withdraws_it(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    prompt_id = _authored_prompt(app_db, fam, author=fam.ruth)
    entry = _answer(app_db, fam, prompt_id, visibility=Visibility.standing)
    login_as(client, app_db, fam.ruth)
    assert len(client.get("/api/notifications").json()["items"]) == 1

    journals_service.set_visibility(app_db, fam.mary.id, entry.id, visibility=Visibility.private)

    assert client.get("/api/notifications").json()["items"] == []


def test_revoked_grant_withdraws_it(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    prompt_id = _authored_prompt(app_db, fam, author=fam.ruth)
    _answer(app_db, fam, prompt_id)
    login_as(client, app_db, fam.ruth)
    assert len(client.get("/api/notifications").json()["items"]) == 1

    grant = app_db.execute(
        select(Grant).where(Grant.journal_id == fam.journal_id, Grant.person_id == fam.ruth.id)
    ).scalar_one()
    app_db.delete(grant)
    app_db.commit()

    assert client.get("/api/notifications").json()["items"] == []


def test_trashing_the_answer_withdraws_it(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    prompt_id = _authored_prompt(app_db, fam, author=fam.ruth)
    entry = _answer(app_db, fam, prompt_id)
    login_as(client, app_db, fam.ruth)
    assert len(client.get("/api/notifications").json()["items"]) == 1

    journals_service.trash_entry(app_db, fam.mary.id, entry.id)

    # Ruth loses the bell; Mary still sees her own trashed entry (the 30-day window).
    assert client.get("/api/notifications").json()["items"] == []
    assert journals_service.get_entry(app_db, fam.mary.id, entry.id).id == entry.id


# --- Idempotency ------------------------------------------------------------------------


def test_double_publish_produces_one_notification(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    prompt_id = _authored_prompt(app_db, fam, author=fam.ruth)
    entry = _answer(app_db, fam, prompt_id)

    journals_service.publish_entry(app_db, fam.mary.id, entry.id)  # publish again

    assert len(_rows_for(app_db, fam.ruth.id)) == 1


def test_narrow_then_rewiden_produces_one_notification(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    prompt_id = _authored_prompt(app_db, fam, author=fam.ruth)
    entry = _answer(app_db, fam, prompt_id, visibility=Visibility.standing)
    journals_service.set_visibility(app_db, fam.mary.id, entry.id, visibility=Visibility.private)
    journals_service.set_visibility(app_db, fam.mary.id, entry.id, visibility=Visibility.standing)

    assert len(_rows_for(app_db, fam.ruth.id)) == 1
    login_as(client, app_db, fam.ruth)
    assert len(client.get("/api/notifications").json()["items"]) == 1


# --- Nobody to notify -------------------------------------------------------------------


def test_journaler_answering_their_own_question_notifies_nobody(
    client: TestClient, app_db: Session
) -> None:
    fam = _family(app_db)
    prompt_id = _authored_prompt(app_db, fam, author=fam.mary)
    _answer(app_db, fam, prompt_id)

    assert _rows_for(app_db, fam.mary.id) == []


def test_reservoir_answer_notifies_nobody(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    reservoir = make_reservoir_prompt(app_db)
    drawn = make_prompt(
        app_db,
        _journal(app_db, fam.journal_id),
        source=PromptSource.reservoir,
        reservoir_prompt_id=reservoir.id,
        author_person_id=None,
    )
    _answer(app_db, fam, drawn.id)

    assert app_db.execute(select(sa.func.count()).select_from(Notification)).scalar_one() == 0


def test_draft_answer_notifies_nobody_yet(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    prompt_id = _authored_prompt(app_db, fam, author=fam.ruth)
    _answer(app_db, fam, prompt_id, publish=False)  # never published — no hook is reached

    assert app_db.execute(select(sa.func.count()).select_from(Notification)).scalar_one() == 0


# --- Read state -------------------------------------------------------------------------


def test_mark_read(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    prompt_id = _authored_prompt(app_db, fam, author=fam.ruth)
    _answer(app_db, fam, prompt_id)
    login_as(client, app_db, fam.ruth)
    notification_id = client.get("/api/notifications").json()["items"][0]["id"]

    response = client.post(f"/api/notifications/{notification_id}/read")

    assert response.status_code == 204
    assert client.get("/api/notifications").json()["items"][0]["read_at"] is not None


def test_mark_read_on_someone_elses_id_is_a_no_op(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    prompt_id = _authored_prompt(app_db, fam, author=fam.ruth)
    _answer(app_db, fam, prompt_id)
    login_as(client, app_db, fam.ruth)
    notification_id = client.get("/api/notifications").json()["items"][0]["id"]

    # Eve targets Ruth's notification id. No 403, no 404 — the row simply is not hers to touch.
    login_as(client, app_db, fam.eve)
    response = client.post(f"/api/notifications/{notification_id}/read")

    assert response.status_code == 204
    row = app_db.get(Notification, notification_id)
    assert row is not None
    app_db.refresh(row)
    assert row.read_at is None


def test_mark_all_read_skips_invisible_rows(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    visible_prompt = _authored_prompt(app_db, fam, author=fam.ruth)
    _answer(app_db, fam, visible_prompt)
    hidden_prompt = _authored_prompt(app_db, fam, author=fam.ruth)
    hidden_entry = _answer(app_db, fam, hidden_prompt, visibility=Visibility.standing)
    # This answer's row exists, but its entry then goes private, so read-all must skip it.
    journals_service.set_visibility(
        app_db, fam.mary.id, hidden_entry.id, visibility=Visibility.private
    )
    login_as(client, app_db, fam.ruth)

    response = client.post("/api/notifications/read-all")

    assert response.json() == {"marked": 1}
    hidden_row = app_db.execute(
        select(Notification).where(
            Notification.person_id == fam.ruth.id,
            sa.func.json_extract(Notification.payload, "$.entry_id") == hidden_entry.id,
        )
    ).scalar_one()
    app_db.refresh(hidden_row)
    assert hidden_row.read_at is None


def test_notifications_are_per_person(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    # Eve must also be able to read her own answer: grant + a place in the standing audience.
    journal = _journal(app_db, fam.journal_id)
    make_grant(app_db, journal, fam.eve, role=GrantRole.viewer)
    default_audience_id = journal.default_audience_id
    assert default_audience_id is not None
    from evertold.models import AudienceMember

    app_db.add(AudienceMember(audience_id=default_audience_id, person_id=fam.eve.id))
    app_db.commit()

    ruth_prompt = _authored_prompt(app_db, fam, author=fam.ruth)
    ruth_entry = _answer(app_db, fam, ruth_prompt, title="Ruth's answer")
    eve_prompt = _authored_prompt(app_db, fam, author=fam.eve)
    eve_entry = _answer(app_db, fam, eve_prompt, title="Eve's answer")

    login_as(client, app_db, fam.ruth)
    ruth_items = client.get("/api/notifications").json()["items"]
    assert [item["entry_id"] for item in ruth_items] == [ruth_entry.id]

    login_as(client, app_db, fam.eve)
    eve_items = client.get("/api/notifications").json()["items"]
    assert [item["entry_id"] for item in eve_items] == [eve_entry.id]


# --- Cross-journal & draft-safety edge cases --------------------------------------------


def test_forged_cross_journal_answered_prompt_id_misattributes_notification(
    client: TestClient, app_db: Session
) -> None:
    """`record_answer` trusts `entry.answered_prompt_id` with no journal-scope check of its
    own; `journals.service.create_entry` is the only writer that enforces "the prompt must
    belong to this journal", the same gap already confirmed for `Entry.answered_prompt` and
    `prompts.service.list_asks` in earlier Viewer Experience phases. If `answered_prompt_id`
    is ever forged (a corrupted row, a future write path that misses the check) to name a
    prompt in an unrelated journal, the prompt's author is notified about an entry that has
    nothing to do with their question -- a misattribution, not a fresh content leak, since
    `list_for` still gates the entry itself through `visible_entry_filter` and Ruth already
    has legitimate access to journal_c below. Documents current behavior; not fixed, matching
    this codebase's flag-not-fix convention for this recurring bug class.
    """
    mary = make_person(app_db, name="Mary")
    ruth = make_person(app_db, name="Ruth")
    nora = make_person(app_db, name="Nora")
    journal_a = make_journal(app_db, mary, title="Mary's journal")
    prompt_in_a = make_prompt(app_db, journal_a, author_person_id=ruth.id)

    journal_c = make_journal(app_db, nora, title="Nora's unrelated journal")
    make_audience(app_db, journal_c, [ruth], name="family", default=True)
    make_grant(app_db, journal_c, ruth, role=GrantRole.viewer)
    unrelated_entry = make_entry(
        app_db, journal_c, status=EntryStatus.draft, title="Nora's unrelated entry"
    )
    unrelated_entry.answered_prompt_id = prompt_in_a.id  # forged: belongs to journal_a
    app_db.commit()
    journals_service.publish_entry(app_db, nora.id, unrelated_entry.id)

    login_as(client, app_db, ruth)
    items = client.get("/api/notifications").json()["items"]

    assert len(items) == 1
    assert items[0]["prompt_id"] == prompt_in_a.id
    assert items[0]["entry_id"] == unrelated_entry.id
    assert items[0]["journal_id"] == journal_c.id


def test_setting_visibility_on_a_still_draft_entry_notifies_nobody_yet(
    client: TestClient, app_db: Session
) -> None:
    """`set_visibility` calls `record_answer` unconditionally -- it never checks whether the
    entry has actually been published. `visible_entry_filter`'s viewer branch requires
    `Entry.status == published`, so a row written for a still-draft entry is written (eagerly,
    as designed) but stays invisible until the entry is actually published. This proves the
    eager-write/gated-read design holds even when `set_visibility` runs before `publish_entry`
    ever has -- a path the existing suite (which always publishes first) never exercised.
    """
    fam = _family(app_db)
    prompt_id = _authored_prompt(app_db, fam, author=fam.ruth)
    entry = make_entry(
        app_db, _journal(app_db, fam.journal_id), status=EntryStatus.draft, title="Still a draft"
    )
    entry.answered_prompt_id = prompt_id
    app_db.commit()

    journals_service.set_visibility(app_db, fam.mary.id, entry.id, visibility=Visibility.standing)

    # The row exists (record_answer ran) but draft status keeps it out of `list_for`.
    assert len(_rows_for(app_db, fam.ruth.id)) == 1
    login_as(client, app_db, fam.ruth)
    response = client.get("/api/notifications")
    assert response.json()["items"] == []
    assert entry.id not in response.text


def test_custom_share_via_audience_delivers_notification(
    client: TestClient, app_db: Session
) -> None:
    """The existing "excluding the asker" test only proves the direct-person-share leg and the
    default-audience `standing` leg of `visible_entry_filter`; a `custom` share naming an
    *audience* the asker belongs to is the third leg (`shared_via_audience`) and had no
    notification-level proof it lands. Closes a coverage gap -- not a bug."""
    fam = _family(app_db)
    custom_audience = make_audience(
        app_db, _journal(app_db, fam.journal_id), [fam.ruth], name="inner-circle"
    )
    prompt_id = _authored_prompt(app_db, fam, author=fam.ruth)
    entry = _answer(
        app_db, fam, prompt_id, visibility=Visibility.custom, title="shared-via-audience"
    )
    share_entry(app_db, entry, audience=custom_audience)
    login_as(client, app_db, fam.ruth)

    items = client.get("/api/notifications").json()["items"]

    assert len(items) == 1
    assert items[0]["entry_id"] == entry.id
    assert items[0]["entry_title"] == "shared-via-audience"


def test_answered_entry_with_no_title_reports_null_title(
    client: TestClient, app_db: Session
) -> None:
    """A drafted-and-published entry can carry `title=None`; the wire shape must serialize
    that as JSON `null`, not crash or coerce it, all the way through `NotificationOut`."""
    fam = _family(app_db)
    prompt_id = _authored_prompt(app_db, fam, author=fam.ruth)
    entry = _answer(app_db, fam, prompt_id, title=None)
    login_as(client, app_db, fam.ruth)

    items = client.get("/api/notifications").json()["items"]

    assert items[0]["entry_id"] == entry.id
    assert items[0]["entry_title"] is None


# --- Read-state edge cases ---------------------------------------------------------------


def test_mark_read_twice_is_idempotent(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    prompt_id = _authored_prompt(app_db, fam, author=fam.ruth)
    _answer(app_db, fam, prompt_id)
    login_as(client, app_db, fam.ruth)
    notification_id = client.get("/api/notifications").json()["items"][0]["id"]

    first = client.post(f"/api/notifications/{notification_id}/read")
    first_read_at = client.get("/api/notifications").json()["items"][0]["read_at"]
    second = client.post(f"/api/notifications/{notification_id}/read")
    second_read_at = client.get("/api/notifications").json()["items"][0]["read_at"]

    assert first.status_code == 204
    assert second.status_code == 204
    assert first_read_at is not None
    assert second_read_at == first_read_at


def test_mark_read_on_a_nonexistent_id_is_a_no_op(client: TestClient, app_db: Session) -> None:
    """Distinct from `test_mark_read_on_someone_elses_id_is_a_no_op`: this id belongs to no
    row at all, not merely to another person -- both must be indistinguishable 204s."""
    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)

    response = client.post("/api/notifications/does-not-exist/read")

    assert response.status_code == 204


def test_unread_count_matches_list_for_unread_only(db_session: Session) -> None:
    fam = _family(db_session)
    prompt_one = _authored_prompt(db_session, fam, author=fam.ruth)
    _answer(db_session, fam, prompt_one, title="First")
    prompt_two = _authored_prompt(db_session, fam, author=fam.ruth)
    entry_two = _answer(db_session, fam, prompt_two, title="Second")

    assert notifications_service.unread_count(db_session, fam.ruth.id) == 2

    views = notifications_service.list_for(db_session, fam.ruth.id).items
    read_target = next(view for view in views if view.entry_id == entry_two.id)
    notifications_service.mark_read(db_session, fam.ruth.id, read_target.notification.id)

    assert notifications_service.unread_count(db_session, fam.ruth.id) == 1
    assert len(notifications_service.list_for(db_session, fam.ruth.id, unread_only=True).items) == 1


def test_mark_all_read_on_an_empty_inbox_returns_zero(db_session: Session) -> None:
    someone = make_person(db_session, name="Nobody's asked anything")
    assert notifications_service.mark_all_read(db_session, someone.id) == 0


# --- Concurrency --------------------------------------------------------------------------


def test_concurrent_publish_can_double_record_the_same_answer(db_session: Session) -> None:
    """`record_answer`'s idempotency is a plain check-then-insert: no DB unique constraint on
    (person_id, kind, entry_id) and no lock guard the gap between the `existing` SELECT and
    the `Notification` insert. This is the same TOCTOU shape already confirmed at
    `_next_custom_position` (prompt fan-out / viewer asks) and `_journal_offer_lock` (cadence
    tick) elsewhere in this codebase. Two overlapping calls into `publish_entry` for the same
    entry -- e.g. a client retrying a timed-out publish request -- can each see "no existing
    row" before either commits, producing two notification rows for one answer. Real threads
    plus a `threading.Barrier` are required to reproduce this deterministically; a
    single-threaded interleave does not, because pysqlite only opens its implicit transaction
    on the first DML statement, not on the `existing` SELECT.
    """
    mary = make_person(db_session, name="Mary")
    ruth = make_person(db_session, name="Ruth")
    journal = make_journal(db_session, mary, title="Mary's journal")
    make_audience(db_session, journal, [ruth], name="family", default=True)
    make_grant(db_session, journal, ruth, role=GrantRole.viewer)
    prompt = make_prompt(db_session, journal, author_person_id=ruth.id)
    entry = make_entry(db_session, journal, status=EntryStatus.draft, title="Our wedding")
    entry.answered_prompt_id = prompt.id
    db_session.commit()
    # Captured as plain strings: `db_session` expires its instances on commit, and letting
    # two threads lazy-load attributes off the *same* (not thread-safe) Session concurrently
    # is a second, accidental race on top of the one this test means to isolate.
    mary_id, ruth_id, entry_id = mary.id, ruth.id, entry.id

    barrier = threading.Barrier(2)
    outcomes: dict[str, object] = {}

    def run(label: str) -> None:
        try:
            with db_module.session_scope() as session:
                real_add = session.add

                def barrier_add(instance: object, *, _add: object = real_add) -> None:
                    # Pause exactly between the "does a row already exist" SELECT (already
                    # run by the time `record_answer` reaches `session.add`) and the write --
                    # the same TOCTOU window `_next_custom_position`'s races exploit.
                    if isinstance(instance, Notification):
                        barrier.wait(timeout=5)
                    _add(instance)

                session.add = barrier_add  # type: ignore[method-assign]
                outcomes[label] = journals_service.publish_entry(session, mary_id, entry_id)
        except BaseException as error:  # noqa: BLE001 -- surfaced across a thread boundary
            outcomes[label] = error

    thread_a = threading.Thread(target=run, args=("a",))
    thread_b = threading.Thread(target=run, args=("b",))
    thread_a.start()
    thread_b.start()
    thread_a.join(timeout=10)
    thread_b.join(timeout=10)

    for label, outcome in outcomes.items():
        assert not isinstance(outcome, BaseException), f"thread {label} raised: {outcome!r}"

    db_session.expire_all()
    rows = _rows_for(db_session, ruth_id)
    # CONFIRMED gap: both threads' "existing" check ran before either committed, so two rows
    # land for one answer. If this assertion ever fails, the race has been fixed -- tighten
    # to `== 1` and drop this comment.
    assert len(rows) == 2


# --- The email counterpart (phase 11) ----------------------------------------------------


def _mailable_family(session: Session) -> Family:
    """`_family`, with Ruth reachable by email so a producer has somewhere to send."""
    fam = _family(session)
    fam.ruth.email = "ruth@example.com"
    session.commit()
    return fam


def _answered_jobs(session: Session) -> list[EmailJob]:
    session.expire_all()
    return list(session.execute(select(EmailJob).where(EmailJob.kind == "answered")).scalars())


def test_answered_is_enqueued_on_record_answer(mailbox: Path, db_session: Session) -> None:
    """The email counterpart of the row `record_answer` writes: same recipient, same entry,
    and ids only — the words are assembled at send time by `mail/context.py`."""
    fam = _mailable_family(db_session)
    prompt_id = _authored_prompt(db_session, fam, author=fam.ruth)
    entry = _answer(db_session, fam, prompt_id)

    jobs = _answered_jobs(db_session)

    assert len(jobs) == 1
    assert jobs[0].person_id == fam.ruth.id
    assert jobs[0].dedupe_key == f"answered:{entry.id}:{fam.ruth.id}"
    assert jobs[0].payload == {"entry_id": entry.id, "prompt_id": prompt_id}


def test_answered_is_not_enqueued_for_the_journaler_own_prompt(
    mailbox: Path, db_session: Session
) -> None:
    """Mirrors `record_answer`'s existing no-op: nobody is waiting on a question the
    Journaler wrote for themselves, so there is no bell and no email."""
    fam = _mailable_family(db_session)
    fam.mary.email = "mary@example.com"
    db_session.commit()
    prompt_id = _authored_prompt(db_session, fam, author=fam.mary)

    _answer(db_session, fam, prompt_id)

    assert _answered_jobs(db_session) == []


def test_answered_is_enqueued_once_per_entry_and_person(mailbox: Path, db_session: Session) -> None:
    """`record_answer` runs again on every visibility change; the second call is a no-op for
    the row, and the `dedupe_key` makes it a no-op for the mail too."""
    fam = _mailable_family(db_session)
    prompt_id = _authored_prompt(db_session, fam, author=fam.ruth)
    entry = _answer(db_session, fam, prompt_id)

    notifications_service.record_answer(db_session, entry)

    assert len(_answered_jobs(db_session)) == 1


def test_answered_is_not_enqueued_when_the_asker_turned_answers_off(
    mailbox: Path, db_session: Session
) -> None:
    """The in-app bell is not a notification preference — the row is still written, only the
    email is skipped."""
    fam = _mailable_family(db_session)
    fam.ruth.notify_answers = False
    db_session.commit()
    prompt_id = _authored_prompt(db_session, fam, author=fam.ruth)

    _answer(db_session, fam, prompt_id)

    assert _answered_jobs(db_session) == []
    assert len(_rows_for(db_session, fam.ruth.id)) == 1


def test_record_answer_works_with_mail_disabled(db_session: Session) -> None:
    """No `mailbox` fixture: with no transport the producer is a no-op, and the bell still
    rings. Email is an optional extra, never a precondition for the in-app record."""
    fam = _mailable_family(db_session)
    prompt_id = _authored_prompt(db_session, fam, author=fam.ruth)

    _answer(db_session, fam, prompt_id)

    assert _answered_jobs(db_session) == []
    assert len(_rows_for(db_session, fam.ruth.id)) == 1


def test_concurrent_publish_race_still_collapses_to_one_email_job(
    mailbox: Path, db_session: Session
) -> None:
    """The known `record_answer` double-insert race
    (`test_concurrent_publish_can_double_record_the_same_answer` above) writes two
    `Notification` rows for one answer. The phase-4 handoff flagged this as worth checking on
    the email side: `enqueue_answered`'s `dedupe_key` is `answered:<entry_id>:<person_id>`,
    identical for both racing calls, so even though the in-app row duplicates, the outbox must
    still collapse to exactly one job."""
    fam = _mailable_family(db_session)
    prompt_id = _authored_prompt(db_session, fam, author=fam.ruth)
    entry = make_entry(
        db_session,
        _journal(db_session, fam.journal_id),
        status=EntryStatus.draft,
        title="Our wedding",
    )
    entry.answered_prompt_id = prompt_id
    db_session.commit()
    mary_id, entry_id = fam.mary.id, entry.id

    barrier = threading.Barrier(2)
    outcomes: dict[str, object] = {}

    def run(label: str) -> None:
        try:
            with db_module.session_scope() as session:
                real_add = session.add

                def barrier_add(instance: object, *, _add: object = real_add) -> None:
                    if isinstance(instance, Notification):
                        barrier.wait(timeout=5)
                    _add(instance)

                session.add = barrier_add  # type: ignore[method-assign]
                outcomes[label] = journals_service.publish_entry(session, mary_id, entry_id)
        except BaseException as error:  # noqa: BLE001 -- surfaced across a thread boundary
            outcomes[label] = error

    thread_a = threading.Thread(target=run, args=("a",))
    thread_b = threading.Thread(target=run, args=("b",))
    thread_a.start()
    thread_b.start()
    thread_a.join(timeout=10)
    thread_b.join(timeout=10)

    for label, outcome in outcomes.items():
        assert not isinstance(outcome, BaseException), f"thread {label} raised: {outcome!r}"

    db_session.expire_all()
    # The known gap: both threads' "existing" check ran before either committed.
    assert len(_rows_for(db_session, fam.ruth.id)) == 2
    # But the outbox has its own, independent guard — the UNIQUE dedupe index — and that one
    # holds even though the in-app one does not.
    assert len(_answered_jobs(db_session)) == 1
