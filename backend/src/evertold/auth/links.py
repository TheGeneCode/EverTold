"""Claim and invite link lifecycle.

A link is a high-entropy random token; only `hash_token(raw)` is stored, so a database leak
yields no usable links. Tokens are single-use and expire after `link_token_ttl_days`.

Re-issuing invalidates every prior unused link for the same person and purpose: re-issue is
the documented recovery path for a lost or leaked link, so the old one must die at that
moment rather than staying live for the rest of its window.
"""

import logging
import secrets
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Literal

import sqlalchemy as sa
from sqlalchemy.orm import Session

from evertold.auth.tokens import hash_token
from evertold.config import get_settings
from evertold.models import LinkPurpose, LinkToken, Person
from evertold.models.base import utcnow

logger = logging.getLogger(__name__)

LINK_TOKEN_BYTES = 32

LinkState = Literal["active", "used", "expired"]


@dataclass(frozen=True)
class IssuedLink:
    """A freshly minted link. The raw token exists here and nowhere else."""

    token: LinkToken
    raw_token: str
    url: str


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


def issue_link(
    session: Session,
    *,
    person: Person,
    purpose: LinkPurpose,
    created_by: Person,
    grant_payload: dict[str, Any] | None = None,
) -> IssuedLink:
    """Mint a link, invalidating any prior unused link for the same person and purpose."""
    _invalidate_unused(session, person_id=person.id, purpose=purpose)

    raw_token = secrets.token_urlsafe(LINK_TOKEN_BYTES)
    token = LinkToken(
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
    url = (
        reset_password_url(raw_token)
        if purpose is LinkPurpose.password_reset
        else claim_url(raw_token)
    )
    return IssuedLink(token=token, raw_token=raw_token, url=url)


def _invalidate_unused(session: Session, *, person_id: str, purpose: LinkPurpose) -> None:
    """Burn this person's outstanding links of one purpose.

    Done through the ORM rather than a Core `update()`: `link_token` carries no `rev`
    today, but "every write goes through the unit of work" is easier to keep universally
    than to re-reason about per table (docs/plan-notes.md). `redeem_link` is the one
    deliberate exception, where atomicity against a concurrent redemption wins.
    """
    stale = (
        session.execute(
            sa.select(LinkToken).where(
                LinkToken.person_id == person_id,
                LinkToken.purpose == purpose,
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
