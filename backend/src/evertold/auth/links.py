"""Claim and invite link lifecycle.

A link is a high-entropy random token; only `hash_token(raw)` is stored, so a database leak
yields no usable links. Tokens are single-use and expire after `link_token_ttl_days`.

Re-issuing invalidates every prior unused link for the same person and purpose: re-issue is
the documented recovery path for a lost or leaked link, so the old one must die at that
moment rather than staying live for the rest of its window.

A link minted *for email* (`emailable=True`) is derived rather than random: its raw token is
an HMAC of its own id under the data-volume link secret (`auth/link_secret.py`). The outbox
job then carries only the id, and the URL is re-derived at send time by
`deliverable_link_url` — so the raw token is never written anywhere, not even into a queued
email. Links shown on screen stay random. Threat model: docs/ops/HARDENING.md § Emailed links.
"""

import base64
import hashlib
import hmac
import logging
import secrets
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Literal

import sqlalchemy as sa
from sqlalchemy.orm import Session

from evertold.auth.link_secret import get_link_secret
from evertold.auth.tokens import hash_token
from evertold.config import get_settings
from evertold.models import LinkPurpose, LinkToken, Person
from evertold.models.base import new_id, utcnow

logger = logging.getLogger(__name__)

LINK_TOKEN_BYTES = 32

#: Domain-separates link derivation from any other use of an HMAC key; the version lets a
#: future scheme change coexist with links already queued under this one.
_DERIVE_CONTEXT = b"evertold-link-v1:"

LinkState = Literal["active", "used", "expired"]


@dataclass(frozen=True)
class IssuedLink:
    """A freshly minted link. The raw token exists here and nowhere else.

    `emailable` marks a derived link whose URL `deliverable_link_url` can rebuild at send
    time; only such a link may be queued for email.
    """

    token: LinkToken
    raw_token: str
    url: str
    emailable: bool = False


class LinkUnusableError(Exception):
    """The token is unknown, already used, or expired — deliberately one case.

    Telling them apart would let a stranger probe which tokens ever existed, so the caller
    has nothing to distinguish and the copy it shows stays the same either way.
    """


def claim_url(raw_token: str) -> str:
    """The URL a Steward hands over.

    The token rides in the **fragment**, which browsers never send to the server, so it
    cannot reach an access log, a proxy log, or a `Referer` header.
    """
    return f"{get_settings().public_base_url.rstrip('/')}/join#{raw_token}"


def reset_password_url(raw_token: str) -> str:
    """The URL a password-reset email hands over.

    Same fragment placement as `claim_url` and for the same reason: the token must never reach
    an access log, a proxy log, or a `Referer` header.
    """
    return f"{get_settings().public_base_url.rstrip('/')}/reset-password#{raw_token}"


def link_url(purpose: LinkPurpose, raw_token: str) -> str:
    """The page a link of this purpose opens: reset links to `/reset-password`, the rest
    to `/join`."""
    if purpose is LinkPurpose.password_reset:
        return reset_password_url(raw_token)
    return claim_url(raw_token)


def derive_link_token(token_id: str) -> str:
    """The raw token of an emailed link, recomputable from its id and the link secret.

    43 urlsafe chars, the same shape as `secrets.token_urlsafe(LINK_TOKEN_BYTES)`, so
    redemption and the claim page cannot tell a derived token from a random one.
    """
    digest = hmac.new(
        get_link_secret(), _DERIVE_CONTEXT + token_id.encode("utf-8"), hashlib.sha256
    ).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def issue_link(
    session: Session,
    *,
    person: Person,
    purpose: LinkPurpose,
    created_by: Person,
    grant_payload: dict[str, Any] | None = None,
    emailable: bool = False,
) -> IssuedLink:
    """Mint a link, invalidating any prior unused link for the same person and purpose.

    `emailable=True` derives the raw token from a fresh id (see `derive_link_token`) so the
    email outbox can carry the id alone; otherwise the token is random.
    """
    invalidate_unused_links(session, person_id=person.id, purposes=(purpose,))

    token_id = new_id()
    raw_token = (
        derive_link_token(token_id) if emailable else secrets.token_urlsafe(LINK_TOKEN_BYTES)
    )
    token = LinkToken(
        id=token_id,
        person_id=person.id,
        token_hash=hash_token(raw_token),
        purpose=purpose,
        grant_payload=grant_payload or {},
        expires_at=utcnow() + timedelta(days=get_settings().link_token_ttl_days),
        created_by=created_by.id,
    )
    session.add(token)
    session.commit()
    logger.info("Issued a %s link %s for person %s", purpose.value, token.id, person.id)
    return IssuedLink(
        token=token,
        raw_token=raw_token,
        url=link_url(purpose, raw_token),
        emailable=emailable,
    )


def deliverable_link_url(session: Session, token_id: str | None) -> str | None:
    """The URL an emailed link job should carry right now, or None to suppress the mail.

    None when: no id (a pre-migration job), no row, used (incl. burned by a re-issue),
    expired, or the re-derived token no longer hashes to the stored one (link_secret lost or
    replaced, or a random on-screen link's id — logged WARNING with the token id, never the
    token). Never raises for any of these: the worker treats None as "sent, nothing to do".
    """
    if not token_id:
        return None
    token = session.get(LinkToken, token_id)
    if token is None:
        logger.info("Suppressed a link email: link %s no longer exists", token_id)
        return None
    if token.used_at is not None:
        logger.info("Suppressed a link email: link %s is already used or superseded", token_id)
        return None
    if token.expires_at <= utcnow():
        logger.info("Suppressed a link email: link %s has expired", token_id)
        return None
    raw_token = derive_link_token(token.id)
    if not hmac.compare_digest(hash_token(raw_token), token.token_hash):
        logger.warning(
            "Suppressed a link email: link %s does not match the link secret "
            "(link_secret lost or replaced?)",
            token_id,
        )
        return None
    return link_url(token.purpose, raw_token)


def invalidate_unused_links(
    session: Session,
    *,
    person_id: str,
    purposes: Iterable[LinkPurpose] = tuple(LinkPurpose),
) -> int:
    """Burn this person's outstanding links of the given purposes (default: every purpose).

    Returns the number burned. Does not commit; callers commit.

    Done through the ORM rather than a Core `update()`: `link_token` carries no `rev`
    today, but "every write goes through the unit of work" is easier to keep universally
    than to re-reason about per table (docs/plan-notes.md). `redeem_link` is the one
    deliberate exception, where atomicity against a concurrent redemption wins.
    """
    stale = (
        session.execute(
            sa.select(LinkToken).where(
                LinkToken.person_id == person_id,
                LinkToken.purpose.in_(list(purposes)),
                LinkToken.used_at.is_(None),
            )
        )
        .scalars()
        .all()
    )
    now = utcnow()
    for token in stale:
        token.used_at = now
        logger.info("Invalidated the superseded link %s", token.id)
    return len(stale)


def redeem_link(session: Session, raw_token: str) -> LinkToken:
    """Consume a token and return it, or raise `LinkUnusableError`.

    `used_at` is stamped but **not committed**: the caller mints the session in the same
    transaction, so a failure there rolls the stamp back rather than burning a person's
    only link for nothing.

    The consuming write is a single conditional `UPDATE ... WHERE used_at IS NULL AND
    expires_at > now`, not a read-then-write: two overlapping requests reading the same
    unconsumed row before either commits must not both conclude the link is theirs to
    redeem. Only the write that actually flips `used_at` wins; the loser's `rowcount` is
    0 and it gets the same `LinkUnusableError` as an unknown token (QA-found race).
    """
    token_hash_value = hash_token(raw_token)
    now = utcnow()
    result = session.execute(
        sa.update(LinkToken)
        .where(
            LinkToken.token_hash == token_hash_value,
            LinkToken.used_at.is_(None),
            LinkToken.expires_at > now,
        )
        .values(used_at=now)
    )
    if result.rowcount != 1:
        # One error for unknown / used / expired: three messages would be three oracles.
        logger.info("Rejected an unusable link token")
        raise LinkUnusableError("That link can't be used.")

    token = session.execute(
        sa.select(LinkToken).where(LinkToken.token_hash == token_hash_value)
    ).scalar_one()
    session.flush()
    logger.info("Redeemed link %s for person %s", token.id, token.person_id)
    return token


def links_for(session: Session, person_id: str) -> Sequence[LinkToken]:
    """Every link ever issued to this person, newest first.

    Used and expired ones are included: a Steward looking at "why can't Grandma get in"
    needs to see that the link was already opened, not an empty list.
    """
    return (
        session.execute(
            sa.select(LinkToken)
            .where(LinkToken.person_id == person_id)
            .order_by(LinkToken.created_at.desc())
        )
        .scalars()
        .all()
    )


def link_state(token: LinkToken) -> LinkState:
    """Presentation-only classification for the admin list.

    NEVER use this in a claim response — that is exactly the distinction `LinkUnusableError`
    exists to hide from an unauthenticated caller.
    """
    if token.used_at is not None:
        return "used"
    if token.expires_at <= utcnow():
        return "expired"
    return "active"
