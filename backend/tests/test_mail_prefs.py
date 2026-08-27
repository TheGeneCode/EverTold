"""`mail/prefs.py`: send-time toggles and the login-free unsubscribe token."""

import logging
import threading

import pytest
import sqlalchemy as sa
from factories import make_person
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from evertold import db
from evertold.auth.tokens import hash_token
from evertold.mail.prefs import (
    UnknownUnsubscribeTokenError,
    all_preferences,
    derive_unsubscribe_token,
    ensure_unsubscribe_token,
    may_send,
    person_by_unsubscribe_token,
    set_preference,
)
from evertold.mail.secret import unsubscribe_secret_path
from evertold.models import Person


def test_defaults_are_all_on(db_session: Session) -> None:
    person = make_person(db_session)

    assert person.notify_nudges is True
    assert person.notify_digest is True
    assert person.notify_answers is True
    assert person.notify_asked is True


def test_may_send_is_false_without_an_address(db_session: Session) -> None:
    person = make_person(db_session)

    assert may_send(person, "nudge") is False


def test_may_send_is_false_when_the_toggle_is_off(db_session: Session) -> None:
    person = make_person(db_session)
    person.email = "sam@example.com"
    person.notify_digest = False
    db_session.commit()

    assert may_send(person, "digest") is False
    assert may_send(person, "nudge") is True


def test_may_send_is_true_for_untoggled_kinds(db_session: Session) -> None:
    person = make_person(db_session)
    person.email = "sam@example.com"
    db_session.commit()

    assert may_send(person, "link") is True


def test_may_send_is_false_for_none() -> None:
    assert may_send(None, "nudge") is False


def test_ensure_unsubscribe_token_is_stable_across_calls(db_session: Session) -> None:
    person = make_person(db_session)

    first = ensure_unsubscribe_token(db_session, person)
    second = ensure_unsubscribe_token(db_session, person)

    assert first == second
    assert first == derive_unsubscribe_token(person.id)


def test_ensure_unsubscribe_token_stores_only_a_hash(db_session: Session) -> None:
    person = make_person(db_session)

    raw = ensure_unsubscribe_token(db_session, person)

    db_session.refresh(person)
    assert person.unsubscribe_token_hash == hash_token(raw)
    row = db_session.execute(
        sa.text("SELECT * FROM person WHERE id = :id"), {"id": person.id}
    ).one()
    assert raw not in str(row)


def test_unsubscribe_tokens_differ_per_person(db_session: Session) -> None:
    people = [make_person(db_session, name=f"P{i}") for i in range(5)]

    tokens = {ensure_unsubscribe_token(db_session, person) for person in people}
    hashes = {hash_token(token) for token in tokens}

    assert len(tokens) == 5
    assert len(hashes) == 5


def test_ensure_unsubscribe_token_writes_nothing_when_already_recorded(
    db_session: Session,
) -> None:
    person = make_person(db_session)
    ensure_unsubscribe_token(db_session, person)

    updates: list[sa.orm.ORMExecuteState] = []

    @sa.event.listens_for(db_session, "do_orm_execute")
    def _record(orm_execute_state: sa.orm.ORMExecuteState) -> None:
        if orm_execute_state.is_update:
            updates.append(orm_execute_state)

    try:
        second = ensure_unsubscribe_token(db_session, person)
    finally:
        sa.event.remove(db_session, "do_orm_execute", _record)

    assert second == derive_unsubscribe_token(person.id)
    assert updates == []


def test_ensure_unsubscribe_token_writes_when_the_stored_hash_is_stale(
    db_session: Session,
) -> None:
    """Companion to `test_ensure_unsubscribe_token_writes_nothing_when_already_recorded`:
    that test's `do_orm_execute`/`is_update` hook proves *absence* of a write, which only
    means something if the same hook would catch a write that *does* happen. Forces the
    self-heal branch (a stored hash that disagrees with the derived token, as a backfilled
    or secret-rotated row would look) and asserts the hook actually recorded the UPDATE."""
    person = make_person(db_session)
    person.unsubscribe_token_hash = "stale-hash-from-a-different-secret"
    db_session.commit()

    updates: list[sa.orm.ORMExecuteState] = []

    @sa.event.listens_for(db_session, "do_orm_execute")
    def _record(orm_execute_state: sa.orm.ORMExecuteState) -> None:
        if orm_execute_state.is_update:
            updates.append(orm_execute_state)

    try:
        token = ensure_unsubscribe_token(db_session, person)
    finally:
        sa.event.remove(db_session, "do_orm_execute", _record)

    assert token == derive_unsubscribe_token(person.id)
    assert len(updates) == 1
    db_session.refresh(person)
    assert person.unsubscribe_token_hash == hash_token(token)


def test_ensure_unsubscribe_token_never_logs_the_raw_token_or_secret(
    db_session: Session, caplog: pytest.LogCaptureFixture
) -> None:
    """`prefs.py`'s module docstring promises the raw token, the derived value, and the
    secret are never logged here. Exercises both the write path (first call) and the
    no-write path (second call) under one `caplog` capture."""
    person = make_person(db_session)

    with caplog.at_level(logging.DEBUG):
        first = ensure_unsubscribe_token(db_session, person)
        second = ensure_unsubscribe_token(db_session, person)

    assert first == second
    for record in caplog.records:
        message = record.getMessage()
        assert first not in message
        assert hash_token(first) not in message


def test_person_by_unsubscribe_token_never_logs_the_raw_token(
    db_session: Session, caplog: pytest.LogCaptureFixture
) -> None:
    person = make_person(db_session)
    token = ensure_unsubscribe_token(db_session, person)
    near_miss = token[:-1] + ("A" if token[-1] != "A" else "B")

    with caplog.at_level(logging.DEBUG):
        person_by_unsubscribe_token(db_session, token)
        with pytest.raises(UnknownUnsubscribeTokenError):
            person_by_unsubscribe_token(db_session, near_miss)

    for record in caplog.records:
        assert token not in record.getMessage()


def test_concurrent_ensure_calls_agree_on_one_token(db_session: Session) -> None:
    person = make_person(db_session)
    person_id = person.id

    barrier = threading.Barrier(2)
    results: list[str] = []
    errors: list[BaseException] = []

    def worker() -> None:
        try:
            barrier.wait(timeout=5)
            with db.session_scope() as session:
                person_obj = session.get(Person, person_id)
                assert person_obj is not None
                results.append(ensure_unsubscribe_token(session, person_obj))
        except BaseException as exc:  # noqa: BLE001 - captured to fail the test loudly
            errors.append(exc)

    t1 = threading.Thread(target=worker)
    t2 = threading.Thread(target=worker)
    t1.start()
    t2.start()
    t1.join(timeout=10)
    t2.join(timeout=10)

    assert not errors, errors
    assert len(results) == 2
    assert results[0] == results[1]
    with db.session_scope() as session:
        stored = session.get(Person, person_id)
        assert stored is not None
        assert stored.unsubscribe_token_hash == hash_token(results[0])


def test_person_by_unsubscribe_token_resolves_the_derived_token(db_session: Session) -> None:
    person = make_person(db_session)
    token = ensure_unsubscribe_token(db_session, person)

    resolved = person_by_unsubscribe_token(db_session, token)

    assert resolved.id == person.id


def test_person_by_unsubscribe_token_rejects_the_stored_hash_itself(db_session: Session) -> None:
    person = make_person(db_session)
    ensure_unsubscribe_token(db_session, person)
    db_session.refresh(person)

    with pytest.raises(UnknownUnsubscribeTokenError):
        person_by_unsubscribe_token(db_session, person.unsubscribe_token_hash)


def test_token_changes_when_the_secret_changes(db_session: Session) -> None:
    person = make_person(db_session)
    first = ensure_unsubscribe_token(db_session, person)

    unsubscribe_secret_path().unlink()

    second = ensure_unsubscribe_token(db_session, person)

    assert second != first
    assert person_by_unsubscribe_token(db_session, second).id == person.id
    with pytest.raises(UnknownUnsubscribeTokenError):
        person_by_unsubscribe_token(db_session, first)


def test_unsubscribe_route_still_flips_a_toggle(client: TestClient, db_session: Session) -> None:
    person = make_person(db_session)
    person.email = "sam@example.com"
    db_session.commit()
    token = ensure_unsubscribe_token(db_session, person)

    response = client.post("/api/unsubscribe", json={"token": token, "kind": "all"})

    assert response.status_code == 200
    assert response.json() == {"ok": True}
    db_session.refresh(person)
    assert person.notify_nudges is False
    assert person.notify_digest is False
    assert person.notify_answers is False
    assert person.notify_asked is False


def test_unknown_token_raises_the_single_error(db_session: Session) -> None:
    with pytest.raises(UnknownUnsubscribeTokenError):
        person_by_unsubscribe_token(db_session, "nonsense")


@pytest.mark.parametrize("blank", ["", "   "])
def test_blank_token_raises_before_querying(db_session: Session, blank: str) -> None:
    with pytest.raises(UnknownUnsubscribeTokenError):
        person_by_unsubscribe_token(db_session, blank)


def test_null_tokens_never_collide_or_match(db_session: Session) -> None:
    for i in range(3):
        make_person(db_session, name=f"P{i}")

    with pytest.raises(UnknownUnsubscribeTokenError):
        person_by_unsubscribe_token(db_session, "anything")


def test_set_preference_rejects_an_unknown_kind(db_session: Session) -> None:
    person = make_person(db_session)

    with pytest.raises(ValueError):
        set_preference(db_session, person, "sms", False)


def test_set_preference_flips_the_right_column(db_session: Session) -> None:
    person = make_person(db_session)

    set_preference(db_session, person, "answered", False)

    assert all_preferences(person) == {
        "nudge": True,
        "digest": True,
        "answered": False,
        "asked": True,
    }


def test_may_send_fails_open_for_an_unrecognized_kind(db_session: Session) -> None:
    """`may_send` only enforces a toggle for kinds present in `TOGGLE_BY_KIND`; anything
    else (a typo, or a future kind added to `render.py` but never wired into the mapping)
    is treated like `link` — always sendable, no toggle checked. Documented here as a
    landmine: a new send-once email kind that forgets to join `TOGGLE_BY_KIND` will
    silently ignore every person's preference rather than fail loudly."""
    person = make_person(db_session)
    person.email = "sam@example.com"
    person.notify_nudges = False
    person.notify_digest = False
    person.notify_answers = False
    db_session.commit()

    assert may_send(person, "digiest") is True  # a typo of "digest", not "digest" itself
    assert may_send(person, "") is True


def test_person_by_unsubscribe_token_rejects_a_near_miss_token(db_session: Session) -> None:
    """A token that differs from a real one by a single trailing character must not
    resolve — confirms exact-match comparison, not a prefix or case-insensitive one."""
    person = make_person(db_session)
    token = ensure_unsubscribe_token(db_session, person)
    flipped_case = token[:-1] + ("A" if token[-1] != "A" else "B")

    with pytest.raises(UnknownUnsubscribeTokenError):
        person_by_unsubscribe_token(db_session, flipped_case)
    with pytest.raises(UnknownUnsubscribeTokenError):
        person_by_unsubscribe_token(db_session, token[:-1])
