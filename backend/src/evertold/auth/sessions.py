"""Device sessions: minting, sliding renewal, revocation, and the session cookie.

Expiry is *computed* — a session is live while `last_seen_at + window > now` — so there is
no `expires_at` column to keep in step. The window is a function of the person's role:
short for a Steward (who can always re-enter a password), ~13 months for everyone else,
because an elder device must never be shown a login screen (docs/UX-PRINCIPLES.md §15).

A raw token exists only in this module's return values and in the cookie. Only
`hash_token(raw)` is ever stored, and the raw value is never logged.
"""

import logging
import secrets
from datetime import datetime, timedelta

from fastapi import Response
from sqlalchemy.orm import Session

from evertold.auth.tokens import hash_token
from evertold.config import get_settings
from evertold.models import DeviceSession, Person, RevokeReason
from evertold.models.base import utcnow

logger = logging.getLogger(__name__)

SESSION_TOKEN_BYTES = 32  # 256 bits from secrets.token_urlsafe

# Substring -> label, most specific first: "iPhone" must beat "Mac" (iOS UA strings mention
# "like Mac OS X"), and "iPad"/"iPhone" must beat the generic mobile fallbacks. A UA-parsing
# dependency is not worth it for a label the Steward only reads to recognise a device.
_DEVICE_LABELS: tuple[tuple[str, str], ...] = (
    ("iPhone", "iPhone"),
    ("iPad", "iPad"),
    ("Android", "Android phone"),
    ("Macintosh", "Mac"),
    ("Mac OS X", "Mac"),
    ("Windows", "Windows PC"),
    ("Linux", "Linux computer"),
)

_FALLBACK_DEVICE_LABEL = "This device"


def new_session_token() -> str:
    """The only place a raw session token is born."""
    return secrets.token_urlsafe(SESSION_TOKEN_BYTES)


def device_label(user_agent: str | None) -> str:
    """A plain-language device name for the Steward's device list."""
    if not user_agent:
        return _FALLBACK_DEVICE_LABEL
    return next(
        (label for needle, label in _DEVICE_LABELS if needle.lower() in user_agent.lower()),
        _FALLBACK_DEVICE_LABEL,
    )


def create_device_session(
    session: Session, person: Person, *, label: str
) -> tuple[DeviceSession, str]:
    """Mint a session row and return it with its RAW token.

    The raw token is returned to the caller (who puts it in a cookie) and nowhere else:
    only its hash reaches the database, and it is never logged.
    """
    raw_token = new_session_token()
    device_session = DeviceSession(
        person_id=person.id,
        token_hash=hash_token(raw_token),
        label=label or _FALLBACK_DEVICE_LABEL,
    )
    session.add(device_session)
    session.commit()
    logger.info("Created device session %s for person %s", device_session.id, person.id)
    return device_session, raw_token


def session_window(*, is_steward: bool) -> timedelta:
    return get_settings().session_window(is_steward=is_steward)


def session_expires_at(device_session: DeviceSession, *, is_steward: bool) -> datetime:
    return device_session.last_seen_at + session_window(is_steward=is_steward)


def is_expired(device_session: DeviceSession, *, is_steward: bool) -> bool:
    return session_expires_at(device_session, is_steward=is_steward) <= utcnow()


def should_touch(device_session: DeviceSession) -> bool:
    """True once `last_seen_at` is older than the touch interval.

    Throttling this is what keeps sliding renewal from putting a write on every single
    authenticated request.
    """
    interval = timedelta(minutes=get_settings().session_touch_interval_minutes)
    return device_session.last_seen_at + interval <= utcnow()


def touch_session(session: Session, device_session: DeviceSession) -> None:
    """Slide the session forward. Callers gate on `should_touch()`."""
    device_session.last_seen_at = utcnow()
    session.commit()


def revoke_session(
    session: Session, device_session: DeviceSession, *, reason: RevokeReason
) -> None:
    """Revoke a session, recording why. Idempotent: re-revoking moves neither field.

    `reason` is required and keyword-only on purpose. `adopt_or_create_session` reuses a row
    only for the reasons that represent something the *person* did, so a new call site that
    silently defaulted would quietly widen what gets resurrected.

    Idempotence covering `revoked_reason` too is load-bearing: a device a Steward signed out
    and later swept again by `remove_person` must keep reading `steward`, or Phase 3's rule
    would resurrect a device the Steward deliberately killed.
    """
    if device_session.revoked_at is None:
        device_session.revoked_at = utcnow()
        device_session.revoked_reason = reason
        session.commit()
        logger.info("Revoked device session %s (%s)", device_session.id, reason.value)


def set_session_cookie(response: Response, raw_token: str, *, is_steward: bool) -> None:
    """Write the session cookie.

    `HttpOnly` keeps it away from scripts, `SameSite=Lax` withholds it on cross-site POSTs
    (the whole CSRF story for v1), and `Secure` is only ever off for plain-http local dev.
    """
    settings = get_settings()
    response.set_cookie(
        settings.session_cookie_name,
        raw_token,
        max_age=int(session_window(is_steward=is_steward).total_seconds()),
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
        path="/",
    )


def clear_session_cookie(response: Response) -> None:
    """Drop the session cookie, matching name and path so the browser really removes it."""
    settings = get_settings()
    response.delete_cookie(
        settings.session_cookie_name,
        path="/",
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
    )
