"""Who may be emailed what, and the login-free way to say "stop".

Two rules:

* **A toggle is checked at send time, never at enqueue time.** A queued job records that
  something happened; whether it may still be delivered is re-decided here, now — the same rule
  `notifications/service.py` is built on.
* **A person with no address is not a special case.** `may_send` returns False for them, so no
  caller anywhere has to remember to check, and the app stays fully usable with zero addresses.
* **A removed person is not a special case either.** `may_send` returns False for them, so a
  queued nudge or digest dies quietly at send time rather than needing every producer to
  remember.
"""

import logging
import secrets

import sqlalchemy as sa
from sqlalchemy.orm import Session

from evertold.models import Person

logger = logging.getLogger(__name__)

UNSUB_TOKEN_BYTES = 32

#: Email kind -> the `person` column that governs it. The single source of truth for the
#: mapping; the API, the unsubscribe route and `may_send` all read it rather than repeating it.
TOGGLE_BY_KIND: dict[str, str] = {
    "nudge": "notify_nudges",
    "digest": "notify_digest",
    "answered": "notify_answers",
    "asked": "notify_asked",
}


class UnknownUnsubscribeTokenError(Exception):
    """The token is unknown — deliberately one case, like `LinkUnusableError`."""


def may_send(person: Person | None, kind: str) -> bool:
    """Whether this person may receive this kind of mail right now.

    `link` (claim/invite delivery) is transactional and has no toggle: it is sent because a
    Steward asked for it by hand, one recipient at a time, and there is nothing to opt out of.
    """
    if person is None or not person.email:
        return False
    if person.removed_at is not None:
        # Every producer calls this, and `mail/worker.py::build_message` re-checks it at send
        # time as the authoritative gate — so one clause here stops all four kinds, including
        # jobs that were already queued when the Steward removed them. `link` mail has no
        # toggle (`TOGGLE_BY_KIND` has no entry for it) and would otherwise sail through.
        return False
    column = TOGGLE_BY_KIND.get(kind)
    if column is None:
        return True
    return bool(getattr(person, column))


def ensure_unsubscribe_token(session: Session, person: Person) -> str:
    """This person's opt-out token — minted on first use, returned unchanged after that.

    Stable on purpose: an unsubscribe link has to still work in an email somebody opens weeks
    later. Rotating per message would silently break every older link in every older inbox,
    and the failure would be invisible until somebody complained they could not opt out.

    Minting is a conditional `UPDATE ... WHERE unsubscribe_token IS NULL`, not a read-then-write
    — the same shape as `auth/links.py::redeem_link` and `mail/queue.py::claim`. Two callers for
    the same person in the same tick (e.g. a nudge job and a digest job) must not each mint and
    commit their own token: the second commit would silently orphan the first token forever,
    breaking every link already built with it. Only the write that actually flips the column
    from NULL wins; the loser re-reads and returns the winner's token instead of its own.
    """
    if person.unsubscribe_token is not None:
        return person.unsubscribe_token

    candidate = secrets.token_urlsafe(UNSUB_TOKEN_BYTES)
    result = session.execute(
        sa.update(Person)
        .where(Person.id == person.id, Person.unsubscribe_token.is_(None))
        .values(unsubscribe_token=candidate)
    )
    session.commit()
    if result.rowcount == 1:
        person.unsubscribe_token = candidate
        logger.info("Minted an unsubscribe token for person %s", person.id)
        return candidate

    session.refresh(person)
    assert person.unsubscribe_token is not None
    return person.unsubscribe_token


def person_by_unsubscribe_token(session: Session, raw_token: str) -> Person:
    """Resolve a token to a person, or raise `UnknownUnsubscribeTokenError`.

    Rejects an empty or whitespace-only token before touching the database. `unsubscribe_token`
    is NULL for most people and SQL never matches NULL by equality, so this is belt-and-braces
    rather than the only guard — but a blank token is a caller bug and deserves to fail loudly.

    One error for every failure, matching `auth/links.py::LinkUnusableError`: two messages
    would be two oracles for probing which tokens exist.
    """
    if not raw_token or not raw_token.strip():
        logger.info("Rejected a blank unsubscribe token")
        raise UnknownUnsubscribeTokenError("That link can't be used.")

    person = session.execute(
        sa.select(Person).where(Person.unsubscribe_token == raw_token)
    ).scalar_one_or_none()
    if person is None:
        logger.info("Rejected an unknown unsubscribe token")
        raise UnknownUnsubscribeTokenError("That link can't be used.")
    return person


def set_preference(session: Session, person: Person, kind: str, enabled: bool) -> None:
    """Flip one toggle. Unknown kinds raise ValueError. Commits."""
    column = TOGGLE_BY_KIND.get(kind)
    if column is None:
        raise ValueError(f"Unknown notification kind: {kind!r}")
    setattr(person, column, enabled)
    session.commit()


def all_preferences(person: Person) -> dict[str, bool]:
    """`{"nudge": bool, "digest": bool, "answered": bool, "asked": bool}` — the API's shape."""
    return {kind: bool(getattr(person, column)) for kind, column in TOGGLE_BY_KIND.items()}
