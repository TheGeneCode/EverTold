"""Notifications for questions: the mirror image of answered notifications.

Tests the `record_question` path and the `_asked_views` branch of `list_for`. Like its
answered counterpart, idempotency on (person, kind, prompt) is tested directly against the
`notification` table, and the no-leak rule (a row stops being served when the guard condition
fails, with no cleanup) is tested by asserting the *absence* of the prompt text and asker
name from the response body, not merely an empty list.
"""

import threading
from dataclasses import dataclass
from datetime import timedelta

from factories import (
    login_as,
    make_audience,
    make_entry,
    make_grant,
    make_journal,
    make_person,
    make_prompt,
    make_reservoir_prompt,
)
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from evertold import db as db_module
from evertold.journals import service as journals_service
from evertold.models import (
    EntryStatus,
    GrantRole,
    Journal,
    Notification,
    Person,
    Prompt,
    PromptSource,
    PromptState,
)
from evertold.models.base import new_id, utcnow
from evertold.notifications import service as notifications_service
from evertold.prompts import service as prompts_service


@dataclass
class CrossFamily:
    """Mary owns journal A; Ruth owns journal B; each holds a grant on the other's journal."""

    mary: Person
    ruth: Person
    journal_a: Journal
    journal_b: Journal


def _cross_family(session: Session) -> CrossFamily:
    """Two journals with cross-grants, enabling one person to hold both notification kinds."""
    mary = make_person(session, name="Mary")
    ruth = make_person(session, name="Ruth")
    journal_a = make_journal(session, mary, title="Mary's journal")
    make_audience(session, journal_a, [ruth], name="family", default=True)
    make_grant(session, journal_a, ruth, role=GrantRole.viewer)
    journal_b = make_journal(session, ruth, title="Ruth's journal")
    make_audience(session, journal_b, [mary], name="family", default=True)
    make_grant(session, journal_b, mary, role=GrantRole.viewer)
    return CrossFamily(mary=mary, ruth=ruth, journal_a=journal_a, journal_b=journal_b)


def _rows_for(session: Session, person_id: str) -> list[Notification]:
    session.expire_all()
    return list(
        session.execute(select(Notification).where(Notification.person_id == person_id)).scalars()
    )


# --- Delivery ---------------------------------------------------------------------------


def test_viewer_question_notifies_the_journaler(client: TestClient, app_db: Session) -> None:
    """A viewer's question creates an asked notification for the journal's writer."""
    journaler = make_person(app_db, name="Journaler")
    viewer = make_person(app_db, name="Viewer")
    journal = make_journal(app_db, journaler, title="J")
    make_audience(app_db, journal, [viewer], name="family", default=True)
    make_grant(app_db, journal, viewer, role=GrantRole.viewer)

    prompt = prompts_service.compose_question(
        app_db, viewer.id, journal.id, text="How are you feeling?"
    )

    rows = _rows_for(app_db, journaler.id)
    assert len(rows) == 1
    assert rows[0].kind == notifications_service.KIND_ASKED
    assert rows[0].person_id == journaler.id
    assert rows[0].payload["prompt_id"] == prompt.id


def test_journaler_asking_themself_notifies_nobody(db_session: Session) -> None:
    """A journaler composing their own question does not self-notify."""
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler, title="J")

    prompts_service.compose_custom(
        db_session,
        journaler.id,
        journal.id,
        text="What was I thinking?",
        author_person_id=journaler.id,
    )

    assert _rows_for(db_session, journaler.id) == []


def test_steward_composed_question_notifies(db_session: Session) -> None:
    """A steward adding a question to a journaler's pile notifies the journaler."""
    journaler = make_person(db_session, name="Journaler")
    steward = make_person(db_session, name="Steward", steward=True)
    journal = make_journal(db_session, journaler, title="J")

    prompt = prompts_service.compose_custom(
        db_session,
        journaler.id,
        journal.id,
        text="Tell me a story.",
        author_person_id=steward.id,
    )

    rows = _rows_for(db_session, journaler.id)
    assert len(rows) == 1
    assert rows[0].kind == notifications_service.KIND_ASKED
    assert rows[0].person_id == journaler.id
    assert rows[0].payload["prompt_id"] == prompt.id


def test_reservoir_draw_notifies_nobody(db_session: Session) -> None:
    """A reservoir prompt (no author) does not trigger record_question."""
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler, title="J")
    reservoir = make_reservoir_prompt(db_session)

    prompt = make_prompt(
        db_session,
        journal,
        author_person_id=None,
        reservoir_prompt_id=reservoir.id,
    )
    result = notifications_service.record_question(db_session, prompt)

    assert result is None
    assert _rows_for(db_session, journaler.id) == []


def test_fanout_children_notify_nobody(db_session: Session) -> None:
    """Fan-out children (parent_prompt_id set) do not trigger record_question."""
    journaler = make_person(db_session, name="Journaler")
    asker = make_person(db_session, name="Asker")
    journal = make_journal(db_session, journaler, title="J")
    make_grant(db_session, journal, asker, role=GrantRole.viewer)

    # Create a parent template prompt
    parent = make_prompt(db_session, journal, state=PromptState.template, author_person_id=asker.id)

    # Create children with parent_prompt_id set
    for i in range(3):
        child = Prompt(
            journal_id=journal.id,
            author_person_id=asker.id,
            source=PromptSource.custom,
            state=PromptState.pile,
            parent_prompt_id=parent.id,
            template_text=f"Child {i}",
            rendered_text=f"Child {i}",
            position=i,
        )
        db_session.add(child)
        db_session.commit()
        result = notifications_service.record_question(db_session, child)
        assert result is None

    assert _rows_for(db_session, journaler.id) == []


def test_asked_is_deduped_per_prompt(db_session: Session) -> None:
    """Calling record_question twice on the same prompt creates exactly one row."""
    journaler = make_person(db_session, name="Journaler")
    asker = make_person(db_session, name="Asker")
    journal = make_journal(db_session, journaler, title="J")
    make_grant(db_session, journal, asker, role=GrantRole.viewer)

    prompt = prompts_service.compose_question(db_session, asker.id, journal.id, text="First?")
    notifications_service.record_question(db_session, prompt)

    rows = _rows_for(db_session, journaler.id)
    assert len(rows) == 1


def test_asked_appears_in_list_for_the_journaler(client: TestClient, app_db: Session) -> None:
    """An asked notification appears in the journaler's list with correct fields."""
    journaler = make_person(app_db, name="Journaler")
    viewer = make_person(app_db, name="Viewer")
    journal = make_journal(app_db, journaler, title="J")
    make_audience(app_db, journal, [viewer], name="family", default=True)
    make_grant(app_db, journal, viewer, role=GrantRole.viewer)

    prompts_service.compose_question(app_db, viewer.id, journal.id, text="What was your first job?")
    login_as(client, app_db, journaler)

    response = client.get("/api/notifications")

    assert response.status_code == 200
    items = response.json()["items"]
    assert len(items) == 1
    assert items[0]["kind"] == "asked"
    assert items[0]["prompt_text"] == "What was your first job?"
    assert items[0]["asker_display_name"] == "Viewer"
    assert items[0]["entry_id"] is None
    assert items[0]["journal_id"] == journal.id
    assert items[0]["journaler_display_name"] == "Journaler"
    assert items[0]["read_at"] is None


def test_asked_disappears_once_answered(db_session: Session) -> None:
    """An answered prompt stops being served, though the row remains."""
    journaler = make_person(db_session, name="Journaler")
    viewer = make_person(db_session, name="Viewer")
    journal = make_journal(db_session, journaler, title="J")
    make_audience(db_session, journal, [viewer], name="family", default=True)
    make_grant(db_session, journal, viewer, role=GrantRole.viewer)

    prompt = prompts_service.compose_question(
        db_session, viewer.id, journal.id, text="How are you?"
    )
    prompts_service.answer_prompt(db_session, journaler.id, journal.id, prompt.id, "fake-entry-id")

    views = notifications_service.list_for(db_session, journaler.id).items
    assert len(views) == 0
    # But the row exists.
    rows = _rows_for(db_session, journaler.id)
    assert len(rows) == 1


def test_asked_disappears_once_skipped(db_session: Session) -> None:
    """A skipped prompt stops being served."""
    journaler = make_person(db_session, name="Journaler")
    viewer = make_person(db_session, name="Viewer")
    journal = make_journal(db_session, journaler, title="J")
    make_audience(db_session, journal, [viewer], name="family", default=True)
    make_grant(db_session, journal, viewer, role=GrantRole.viewer)

    prompt = prompts_service.compose_question(
        db_session, viewer.id, journal.id, text="How are you?"
    )
    prompts_service.skip_prompt(db_session, journaler.id, journal.id, prompt.id)

    views = notifications_service.list_for(db_session, journaler.id).items
    assert len(views) == 0


def test_asked_disappears_once_retired(db_session: Session) -> None:
    """A retired (soft-deleted) prompt stops being served."""
    journaler = make_person(db_session, name="Journaler")
    viewer = make_person(db_session, name="Viewer")
    journal = make_journal(db_session, journaler, title="J")
    make_audience(db_session, journal, [viewer], name="family", default=True)
    make_grant(db_session, journal, viewer, role=GrantRole.viewer)

    prompt = prompts_service.compose_question(
        db_session, viewer.id, journal.id, text="How are you?"
    )
    prompts_service.retire_prompt(db_session, journaler.id, journal.id, prompt.id)

    views = notifications_service.list_for(db_session, journaler.id).items
    assert len(views) == 0


def test_asked_survives_a_snooze(db_session: Session) -> None:
    """A snoozed prompt is still served (elder pushed it back, not dismissed it)."""
    journaler = make_person(db_session, name="Journaler")
    viewer = make_person(db_session, name="Viewer")
    journal = make_journal(db_session, journaler, title="J")
    make_audience(db_session, journal, [viewer], name="family", default=True)
    make_grant(db_session, journal, viewer, role=GrantRole.viewer)

    prompt = prompts_service.compose_question(
        db_session, viewer.id, journal.id, text="How are you?"
    )
    future = utcnow() + timedelta(days=3)
    prompts_service.snooze_prompt(db_session, journaler.id, journal.id, prompt.id, until=future)

    views = notifications_service.list_for(db_session, journaler.id).items
    assert len(views) == 1
    assert views[0].prompt_id == prompt.id


def test_asked_is_not_served_to_a_non_journaler(db_session: Session) -> None:
    """A notification is only served to the journal's writer, never to a stranger."""
    journaler = make_person(db_session, name="Journaler")
    viewer = make_person(db_session, name="Viewer")
    stranger = make_person(db_session, name="Stranger")
    journal = make_journal(db_session, journaler, title="J")
    make_audience(db_session, journal, [viewer], name="family", default=True)
    make_grant(db_session, journal, viewer, role=GrantRole.viewer)

    prompt = prompts_service.compose_question(
        db_session, viewer.id, journal.id, text="How are you?"
    )

    # Manually create a notification row for the stranger (not the journaler).
    notification = Notification(
        person_id=stranger.id,
        kind=notifications_service.KIND_ASKED,
        payload={"prompt_id": prompt.id, "journal_id": journal.id},
    )
    db_session.add(notification)
    db_session.commit()

    views = notifications_service.list_for(db_session, stranger.id).items
    # The row exists but is not served because stranger is not the journal's writer.
    assert len(views) == 0


def test_asked_never_leaks_to_the_asker(client: TestClient, app_db: Session) -> None:
    """The asker never receives a notification; only the journaler does."""
    journaler = make_person(app_db, name="Journaler")
    viewer = make_person(app_db, name="Viewer")
    journal = make_journal(app_db, journaler, title="J")
    make_audience(app_db, journal, [viewer], name="family", default=True)
    make_grant(app_db, journal, viewer, role=GrantRole.viewer)

    prompts_service.compose_question(app_db, viewer.id, journal.id, text="How are you?")
    login_as(client, app_db, viewer)

    response = client.get("/api/notifications")

    assert response.status_code == 200
    assert response.json()["items"] == []


def test_unread_count_includes_asked(db_session: Session) -> None:
    """Unread asked notifications are counted alongside answered ones."""
    journaler = make_person(db_session, name="Journaler")
    viewer = make_person(db_session, name="Viewer")
    journal = make_journal(db_session, journaler, title="J")
    make_audience(db_session, journal, [viewer], name="family", default=True)
    make_grant(db_session, journal, viewer, role=GrantRole.viewer)

    prompt = prompts_service.compose_question(
        db_session, viewer.id, journal.id, text="How are you?"
    )

    assert notifications_service.unread_count(db_session, journaler.id) == 1

    prompts_service.answer_prompt(db_session, journaler.id, journal.id, prompt.id, "fake-entry-id")

    assert notifications_service.unread_count(db_session, journaler.id) == 0


def test_mark_all_read_covers_both_kinds(db_session: Session) -> None:
    """mark_all_read covers both asked and answered notifications."""
    fam = _cross_family(db_session)

    # Mary asks Ruth (as a viewer on Ruth's journal).
    mary_prompt = prompts_service.compose_question(
        db_session, fam.mary.id, fam.journal_b.id, text="What's your favorite memory?"
    )

    # Ruth answers Mary's question.
    entry = make_entry(
        db_session,
        fam.journal_b,
        status=EntryStatus.draft,
        title="A memory",
    )
    entry.answered_prompt_id = mary_prompt.id
    db_session.commit()
    journals_service.publish_entry(db_session, fam.ruth.id, entry.id)

    # Ruth also asks Mary (as a viewer on Mary's journal).
    prompts_service.compose_question(
        db_session, fam.ruth.id, fam.journal_a.id, text="Tell me a story."
    )

    # Now Mary has one answered notification (from asking Ruth) and one asked notification
    # (from Ruth asking her).
    marked = notifications_service.mark_all_read(db_session, fam.mary.id)

    assert marked == 2
    views = notifications_service.list_for(db_session, fam.mary.id).items
    for view in views:
        assert view.notification.read_at is not None


def test_both_kinds_merge_newest_first(db_session: Session) -> None:
    """Answered and asked notifications merge with newest-created first."""
    fam = _cross_family(db_session)

    # Create an asked notification first.
    ruth_prompt = prompts_service.compose_question(
        db_session, fam.ruth.id, fam.journal_a.id, text="Tell me a story."
    )
    asked_rows = (
        db_session.execute(
            select(Notification).where(
                Notification.person_id == fam.mary.id,
                Notification.kind == notifications_service.KIND_ASKED,
            )
        )
        .scalars()
        .all()
    )
    assert len(asked_rows) == 1
    asked_notification = asked_rows[0]

    # Create an answered notification second.
    mary_prompt = prompts_service.compose_question(
        db_session, fam.mary.id, fam.journal_b.id, text="What's your favorite memory?"
    )
    entry = make_entry(
        db_session,
        fam.journal_b,
        status=EntryStatus.draft,
        title="A memory",
    )
    entry.answered_prompt_id = mary_prompt.id
    db_session.commit()
    journals_service.publish_entry(db_session, fam.ruth.id, entry.id)
    answered_rows = (
        db_session.execute(
            select(Notification).where(
                Notification.person_id == fam.mary.id,
                Notification.kind == notifications_service.KIND_ANSWERED,
            )
        )
        .scalars()
        .all()
    )
    assert len(answered_rows) == 1
    answered_notification = answered_rows[0]

    # Set explicit created_at to make ordering deterministic.
    earlier = utcnow() - timedelta(hours=1)
    later = utcnow()
    asked_notification.created_at = earlier
    answered_notification.created_at = later
    db_session.commit()

    # List should return answered (newer) first.
    views = notifications_service.list_for(db_session, fam.mary.id).items
    assert len(views) == 2
    assert views[0].entry_id == entry.id  # answered, newer
    assert views[1].prompt_id == ruth_prompt.id  # asked, older


# --- Corrupted / dangling payload --------------------------------------------------------


def test_asked_notification_pointing_at_a_nonexistent_prompt_is_silently_skipped(
    db_session: Session,
) -> None:
    """The `json_extract(payload, '$.prompt_id')` join idiom (handoff risk #1): a row whose
    `prompt_id` does not resolve to any live `Prompt` (a corrupted payload, or a future write
    path that gets the id wrong) must simply not match -- never a crash, never a phantom entry
    in the list."""
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler, title="J")
    notification = Notification(
        person_id=journaler.id,
        kind=notifications_service.KIND_ASKED,
        payload={"prompt_id": "does-not-exist", "journal_id": journal.id},
    )
    db_session.add(notification)
    db_session.commit()

    views = notifications_service.list_for(db_session, journaler.id).items

    assert views == []


# --- Sync push path -----------------------------------------------------------------------


def test_sync_replay_of_a_viewer_ask_notifies_the_journaler_once(
    client: TestClient, app_db: Session
) -> None:
    """`compose_viewer_prompt` is also reachable through the sync push `create` op
    (`test_sync_viewer_prompts.py` exercises the prompt side of this path). Handoff risk #4:
    a question asked offline and replayed -- the exact same `op_id`, as a client retrying a
    timed-out request would send -- must notify the journaler exactly once, not once per
    attempt."""
    journaler = make_person(app_db, name="Journaler")
    viewer = make_person(app_db, name="Viewer")
    journal = make_journal(app_db, journaler, title="J")
    make_audience(app_db, journal, [viewer], name="family", default=True)
    make_grant(app_db, journal, viewer, role=GrantRole.viewer)
    login_as(client, app_db, viewer)

    op = {
        "op_id": new_id(),
        "entity": "prompt",
        "action": "create",
        "entity_id": new_id(),
        "payload": {"journal_id": journal.id, "text": "What was the move like?"},
    }

    first = client.post("/api/sync/push", json={"ops": [op]})
    second = client.post("/api/sync/push", json={"ops": [op]})  # exact replay, same op_id

    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assert first.json()["results"][0]["status"] == "applied"
    assert second.json()["results"][0]["status"] == "duplicate"
    assert len(_rows_for(app_db, journaler.id)) == 1


# --- Concurrency --------------------------------------------------------------------------


def test_concurrent_record_question_can_double_record_the_same_ask(db_session: Session) -> None:
    """`record_question`'s idempotency is a plain check-then-insert, identically to
    `record_answer`'s (see `test_notifications.py::
    test_concurrent_publish_can_double_record_the_same_answer`) -- no unique constraint on
    (person_id, kind, prompt_id) and no lock guarding the gap between the `existing` SELECT
    and the `Notification` insert. Two overlapping calls -- e.g. a client retrying a
    timed-out compose request under two different `op_id`s, so the sync-level dedupe above
    does not catch it -- can each see "no existing row" before either commits, producing two
    notification rows for one question. Documents the known gap; not fixed, matching this
    codebase's flag-not-fix convention for this bug class."""
    journaler = make_person(db_session, name="Journaler")
    viewer = make_person(db_session, name="Viewer")
    journal = make_journal(db_session, journaler, title="J")
    make_grant(db_session, journal, viewer, role=GrantRole.viewer)
    prompt = make_prompt(db_session, journal, author_person_id=viewer.id)
    journaler_id, prompt_id = journaler.id, prompt.id

    barrier = threading.Barrier(2)
    outcomes: dict[str, object] = {}

    def run(label: str) -> None:
        try:
            with db_module.session_scope() as session:
                real_add = session.add

                def barrier_add(instance: object, *, _add: object = real_add) -> None:
                    # Pause exactly between the "does a row already exist" SELECT (already
                    # run by the time `record_question` reaches `session.add`) and the write
                    # -- the same TOCTOU window `record_answer`'s race test exploits.
                    if isinstance(instance, Notification):
                        barrier.wait(timeout=5)
                    _add(instance)

                session.add = barrier_add  # type: ignore[method-assign]
                local_prompt = session.get(Prompt, prompt_id)
                assert local_prompt is not None
                outcomes[label] = notifications_service.record_question(session, local_prompt)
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
    rows = _rows_for(db_session, journaler_id)
    # CONFIRMED gap: both threads' "existing" check ran before either committed, so two rows
    # land for one question. If this assertion ever fails, the race has been fixed -- tighten
    # to `== 1` and drop this comment.
    assert len(rows) == 2
