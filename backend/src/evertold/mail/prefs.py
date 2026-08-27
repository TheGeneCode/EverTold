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

import base64
import hashlib
import hmac
import logging

import sqlalchemy as sa
from sqlalchemy.orm import Session

from evertold.auth.tokens import hash_token
from evertold.mail.secret import get_unsubscribe_secret
from evertold.models import Person

logger = logging.getLogger(__name__)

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


def derive_unsubscribe_token(person_id: str) -> str:
    """This person's opt-out token: HMAC-SHA256 of their id under the instance secret.

    Derived rather than random so it is reproducible forever. That is what makes hashed
    storage possible at all: a hashed *random* token could never be re-emitted, and an
    unsubscribe link has to still work in an email somebody opens weeks later. 43 urlsafe
    characters — the same shape and entropy `secrets.token_urlsafe(32)` produced before, so
    `mail/links.py` and the frontend unsubscribe page are unaffected.
    """
    mac = hmac.new(get_unsubscribe_secret(), person_id.encode("utf-8"), hashlib.sha256)
    return base64.urlsafe_b64encode(mac.digest()).rstrip(b"=").decode("ascii")


def ensure_unsubscribe_token(session: Session, person: Person) -> str:
    """This person's opt-out token, with its hash recorded so the route can resolve it.

    The token is derived, not minted, so this is idempotent and — unlike the random-token
    version it replaces — needs no conditional `UPDATE ... WHERE ... IS NULL` race guard:
    two builders in the same tick (a nudge job and a digest job, say) compute identical
    bytes, so whichever write lands last lands the same value. The common path writes
    nothing at all.

    The write is also the self-heal. If the stored hash disagrees with the derived token —
    a row backfilled from the old plaintext column by migration 9c1e5b7a3d20, or a data
    volume restored without its `unsubscribe_secret` file — it is rewritten here, and this
    email's link works. The cost is that the person's *older* links stop working, which is
    the one-time price of the migration and is why `mail/secret.py` asks for the secret to
    be kept in the backup set.
    """
    raw = derive_unsubscribe_token(person.id)
    expected = hash_token(raw)
    if person.unsubscribe_token_hash == expected:
        return raw

    session.execute(
        sa.update(Person).where(Person.id == person.id).values(unsubscribe_token_hash=expected)
    )
    session.commit()
    person.unsubscribe_token_hash = expected
    # The person id, never the token or its hash.
    logger.info("Recorded the unsubscribe token hash for person %s", person.id)
    return raw


def person_by_unsubscribe_token(session: Session, raw_token: str) -> Person:
    """Resolve a token to a person, or raise `UnknownUnsubscribeTokenError`.

    Rejects an empty or whitespace-only token before touching the database. Comparison is on
    `hash_token(raw)` against `unsubscribe_token_hash`, so nothing here ever holds a usable
    credential; `unsubscribe_token_hash` is NULL for anyone who has never been emailed and
    SQL never matches NULL by equality, so a blank token could not match anyway — but it is a
    caller bug and deserves to fail loudly rather than hash the empty string and miss.

    One error for every failure, matching `auth/links.py::LinkUnusableError`: two messages
    would be two oracles for probing which tokens exist.
    """
    if not raw_token or not raw_token.strip():
        logger.info("Rejected a blank unsubscribe token")
        raise UnknownUnsubscribeTokenError("That link can't be used.")

    person = session.execute(
        sa.select(Person).where(Person.unsubscribe_token_hash == hash_token(raw_token))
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
