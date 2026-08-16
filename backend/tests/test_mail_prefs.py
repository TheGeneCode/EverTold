"""`mail/prefs.py`: send-time toggles and the login-free unsubscribe token."""

import secrets
import threading

import pytest
from factories import make_person
from sqlalchemy.orm import Session

from evertold import db
from evertold.mail.prefs import (
    UnknownUnsubscribeTokenError,
    all_preferences,
    ensure_unsubscribe_token,
    may_send,
    person_by_unsubscribe_token,
    set_preference,
)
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


def test_token_is_minted_once_and_is_stable(db_session: Session) -> None:
    person = make_person(db_session)

    first = ensure_unsubscribe_token(db_session, person)
    second = ensure_unsubscribe_token(db_session, person)

    assert first == second
    db_session.refresh(person)
    assert person.unsubscribe_token == first


def test_token_is_high_entropy(db_session: Session) -> None:
    tokens = {
        ensure_unsubscribe_token(db_session, make_person(db_session, name=f"P{i}"))
        for i in range(50)
    }

    assert len(tokens) == 50
    assert all(len(token) >= 40 for token in tokens)


def test_token_resolves_back_to_the_person(db_session: Session) -> None:
    person = make_person(db_session)
    token = ensure_unsubscribe_token(db_session, person)

    resolved = person_by_unsubscribe_token(db_session, token)

    assert resolved.id == person.id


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


def test_ensure_unsubscribe_token_concurrent_mint_is_not_racy(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`ensure_unsubscribe_token` mints via a conditional `UPDATE ... WHERE
    unsubscribe_token IS NULL`, the same shape as `auth/links.py::redeem_link` and
    `mail/queue.py::claim` — not a read-then-write. Two concurrent callers for the same
    person (e.g. a digest job and a nudge job in the same tick) must both end up with the
    one token that is actually persisted; only one `UPDATE` may flip the column, and the
    loser re-reads rather than committing a second, orphaned token."""
    person = make_person(db_session)
    person_id = person.id

    barrier = threading.Barrier(2)
    original_token_urlsafe = secrets.token_urlsafe

    def synced_token_urlsafe(nbytes: int) -> str:
        barrier.wait(timeout=5)
        return original_token_urlsafe(nbytes)

    monkeypatch.setattr(secrets, "token_urlsafe", synced_token_urlsafe)

    results: list[str] = []
    errors: list[BaseException] = []

    def worker() -> None:
        try:
            with db.session_scope() as session:
                person_obj = session.get(Person, person_id)
                assert person_obj is not None
                token = ensure_unsubscribe_token(session, person_obj)
                results.append(token)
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
    # This is the property that should hold and currently does not: every concurrent
    # caller for the same person must be handed the one token that ends up persisted.
    assert results[0] == results[1]
