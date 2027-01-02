"""Device sessions: minting, sliding renewal, revocation, and the session cookie.

Expiry is *computed* — a session is live while `last_seen_at + window > now` — so there is
no `expires_at` column to keep in step. The window is a function of the person's role:
short for a Steward (who can always re-enter a password), ~13 months for everyone else,
because an elder device must never be shown a login screen (docs/UX-PRINCIPLES.md §15).

Two raw secrets exist only in this module's return values and in cookies: the session token,
and the browser's long-lived device key. Only `hash_token(raw)` is ever stored for either,
and neither raw value is ever logged.
"""

import logging
import re
import secrets
from datetime import datetime, timedelta

import sqlalchemy as sa
from fastapi import Response
from sqlalchemy.orm import Session

from evertold.auth.tokens import hash_token
from evertold.config import get_settings
from evertold.models import DeviceSession, Person, RevokeReason
from evertold.models.base import utcnow

logger = logging.getLogger(__name__)

SESSION_TOKEN_BYTES = 32  # 256 bits from secrets.token_urlsafe

DEVICE_KEY_BYTES = 32  # 256 bits, same as the session token

# What `new_device_key` produces: 32 bytes as unpadded URL-safe base64.
_DEVICE_KEY_RE = re.compile(r"[A-Za-z0-9_-]{43}")

# Which revoked rows a returning browser may take back. Everything here is something the
# PERSON did; `RevokeReason.steward` and `RevokeReason.person_removed` are the Steward's
# deliberate acts and are deliberately absent — a device the Steward signed out must not come
# back to life just because somebody knew the password (user decision, 2026-09-04).
ADOPTABLE_REASONS: frozenset[RevokeReason] = frozenset(
    {RevokeReason.signed_out, RevokeReason.password_reset, RevokeReason.claim_replaced}
)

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


def new_device_key() -> str:
    """The only place a raw device key is born. Never logged, stored only as its hash."""
    return secrets.token_urlsafe(DEVICE_KEY_BYTES)


def _well_formed_device_key(candidate: str | None) -> str | None:
    """`candidate` if it has the shape of a key minted here, else None.

    The value comes from the browser and is written back as a two-year cookie, so anything
    else is treated as no key at all rather than kept: a short or guessable key would become
    this browser's identity. Shape only. Whether the key is *known* is the database's answer.
    """
    return candidate if candidate and _DEVICE_KEY_RE.fullmatch(candidate) else None


def device_label(user_agent: str | None) -> str:
    """A plain-language device name for the Steward's device list."""
    if not user_agent:
        return _FALLBACK_DEVICE_LABEL
    return next(
        (label for needle, label in _DEVICE_LABELS if needle.lower() in user_agent.lower()),
        _FALLBACK_DEVICE_LABEL,
    )


def create_device_session(
    session: Session, person: Person, *, label: str, device_key_hash: str | None = None
) -> tuple[DeviceSession, str]:
    """Mint a session row and return it with its RAW token.

    The raw token is returned to the caller (who puts it in a cookie) and nowhere else:
    only its hash reaches the database, and it is never logged.

    `device_key_hash` is the hash of the browser's device key, when there is one. Seeded and
    test-made sessions pass no key and are simply never adopted.
    """
    raw_token = new_session_token()
    device_session = DeviceSession(
        person_id=person.id,
        token_hash=hash_token(raw_token),
        label=label or _FALLBACK_DEVICE_LABEL,
        device_key_hash=device_key_hash,
    )
    session.add(device_session)
    session.commit()
    logger.info("Created device session %s for person %s", device_session.id, person.id)
    return device_session, raw_token


def _adoptable_session(session: Session, *, person_id: str, key_hash: str) -> DeviceSession | None:
    """This browser's row for this person, if it may be handed back.

    Both conditions matter. `person_id` is the shared-tablet rule: two people signing in on
    one family iPad each own a row under the same device key, and neither may ever be handed
    the other's — the same rule `api/auth.py::claim` already applies to its session cookie.
    The reason filter is the Steward rule: see `ADOPTABLE_REASONS`.

    Newest first, because a Steward revoke leaves its row in place and a later sign-in mints a
    successor beside it under the same key; the successor is the one that must be found.
    """
    return (
        session.execute(
            sa.select(DeviceSession)
            .where(
                DeviceSession.person_id == person_id,
                DeviceSession.device_key_hash == key_hash,
                sa.or_(
                    DeviceSession.revoked_at.is_(None),
                    DeviceSession.revoked_reason.in_(tuple(ADOPTABLE_REASONS)),
                ),
            )
            .order_by(DeviceSession.created_at.desc())
            .limit(1)
        )
        .scalars()
        .first()
    )


def adopt_or_create_session(
    session: Session, person: Person, *, label: str, device_key: str | None
) -> tuple[DeviceSession, str, str]:
    """This browser's session for `person`: its row, a RAW session token, a RAW device key.

    The fix for phantom devices. A `device_session` row used to record one *sign-in*, so
    a Steward signing out and back in grew the list by one every time and nothing could ever
    remove the dead row (`sync_op.device_session_id` is a non-null FK). Now one browser owns
    one row and signs back into it.

    Reuse rotates the row **in place**: a fresh `token_hash`, `revoked_at` and
    `revoked_reason` cleared, `last_seen_at` moved to now. Three things it deliberately does
    NOT touch:

    * `label` — a Steward's rename must survive a sign-out cycle, and
      re-deriving it from the user agent would silently undo one.
    * `id` — `sync_op.device_session_id` points at it, and the sync/search rate-limit buckets
      are keyed on it. A stable id is what makes reuse cheaper than replacement.
    * `created_at` — it means when this browser first appeared, which is still true.

    `device_key` is whatever the browser's cookie carried, or None (first ever visit, cleared
    cookies, a private window, a client that refuses cookies). A value that is not shaped like
    a key minted here counts as None. None simply means no row can be matched: a fresh key is
    minted and a fresh row created. The returned raw key is always the one to write back, so
    the cookie's expiry rolls forward on every sign-in.

    **This is not an authentication path.** A device key alone proves nothing and
    `auth/deps.py::resolve_current_person` never reads it; every caller of this function has
    already verified a password or redeemed a single-use link. Nothing here may ever be
    changed into a way of getting a session without one.
    """
    known_key = _well_formed_device_key(device_key)
    raw_device_key = known_key or new_device_key()
    key_hash = hash_token(raw_device_key)

    existing = (
        _adoptable_session(session, person_id=person.id, key_hash=key_hash) if known_key else None
    )
    if existing is not None:
        raw_token = new_session_token()
        # A conditional `UPDATE ... WHERE <still adoptable>`, not a read-then-write: a
        # Steward's revoke landing in the gap between the SELECT above and this write must
        # not be silently overwritten by a login that read the row while it was still
        # live. Same idiom as `auth/links.py::redeem_link`'s atomic redemption. `rowcount`
        # of 0 means someone else revoked it out from under us in that gap; falling
        # through to mint a fresh row beats returning a "successful" sign-in for a row
        # that is, at this instant, dead.
        result = session.execute(
            sa.update(DeviceSession)
            .where(
                DeviceSession.id == existing.id,
                sa.or_(
                    DeviceSession.revoked_at.is_(None),
                    DeviceSession.revoked_reason.in_(tuple(ADOPTABLE_REASONS)),
                ),
            )
            .values(
                token_hash=hash_token(raw_token),
                revoked_at=None,
                revoked_reason=None,
                last_seen_at=utcnow(),
            )
        )
        session.commit()
        if result.rowcount:
            session.refresh(existing)
            logger.info("Reused device session %s for person %s", existing.id, person.id)
            return existing, raw_token, raw_device_key

    device_session, raw_token = create_device_session(
        session, person, label=label, device_key_hash=key_hash
    )
    return device_session, raw_token, raw_device_key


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


def set_device_cookie(response: Response, raw_device_key: str) -> None:
    """Write (or refresh) the persistent device-key cookie.

    Same flags as the session cookie — HttpOnly keeps it away from scripts, `SameSite=Lax`
    withholds it on cross-site POSTs, `Secure` is only ever off for plain-http local dev — and
    a far longer `max-age`, refreshed on every sign-in.

    There is deliberately no `clear_device_cookie`, and `logout` deliberately does not clear
    this one: the cookie outliving the session is the entire mechanism by which a returning
    browser is recognised. A "sign out and forget this device" affordance was considered and
    dropped for v1 (user decision, 2026-09-04).
    """
    settings = get_settings()
    response.set_cookie(
        settings.device_cookie_name,
        raw_device_key,
        max_age=int(timedelta(days=settings.device_key_ttl_days).total_seconds()),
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
