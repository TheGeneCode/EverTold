"""Bootstrap, login, logout, and the pre-auth status probe.

Claim links (how everyone who is not the Steward gets in) are phase 2; this module only
covers the password path, which only a Steward ever walks.
"""

import logging
from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from evertold.api.schemas import (
    AuthStatusOut,
    BootstrapIn,
    ClaimIn,
    ClaimOut,
    ClaimUnusableOut,
    HelpContactOut,
    LoginIn,
    MePatch,
    PersonOut,
)
from evertold.auth.deps import CurrentPersonDep, resolve_current_person
from evertold.auth.links import LinkUnusableError, redeem_link
from evertold.auth.passwords import hash_password, needs_rehash, verify_password
from evertold.auth.ratelimit import RateLimit, client_bucket, limiter
from evertold.auth.sessions import (
    clear_session_cookie,
    create_device_session,
    device_label,
    revoke_session,
    set_session_cookie,
)
from evertold.config import get_settings
from evertold.db import get_session
from evertold.models import Journal, LinkPurpose, LinkToken, Person
from evertold.people import service as people_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["auth"])

_ALREADY_SET_UP = "Evertold is already set up."
# One message for a wrong password and for a name that does not exist: telling them apart
# would confirm which Steward names are real.
_BAD_CREDENTIALS = "That name and password don't match."
_TOO_MANY_ATTEMPTS = "Too many attempts. Please wait a few minutes and try again."


def _steward_exists(db: Session) -> bool:
    found = db.execute(select(Person.id).where(Person.is_steward.is_(True)).limit(1)).first()
    return found is not None


def _enforce_rate_limit(request: Request, prefix: str) -> None:
    """Fixed-window limit per client address.

    Bootstrap and login count into *separate* buckets. Sharing one lets anything that keeps
    POSTing to an already-set-up instance — a stale bookmark, a scanner — exhaust the budget
    on 409s and lock the real Steward out of a correct-password login.
    """
    limit = RateLimit(
        max_attempts=get_settings().login_attempts_per_hour, window=timedelta(hours=1)
    )
    if not limiter.check(client_bucket(request, prefix), limit):
        logger.warning("Rate-limited a %s attempt", prefix)
        raise HTTPException(status_code=429, detail=_TOO_MANY_ATTEMPTS)


def _sign_in(
    db: Session, response: Response, person: Person, *, user_agent: str | None
) -> PersonOut:
    """Mint a session for `person` and put its cookie on the response."""
    _, raw_token = create_device_session(db, person, label=device_label(user_agent))
    set_session_cookie(response, raw_token, is_steward=person.is_steward)
    return PersonOut.model_validate(person)


@router.get("/status")
def auth_status(
    request: Request,
    db: Annotated[Session, Depends(get_session)],
) -> AuthStatusOut:
    """Never 401s — the SPA calls this before it knows anything about the instance."""
    return AuthStatusOut(
        setup_complete=_steward_exists(db),
        signed_in=resolve_current_person(request, db) is not None,
    )


@router.post("/bootstrap")
def bootstrap(
    payload: BootstrapIn,
    request: Request,
    response: Response,
    db: Annotated[Session, Depends(get_session)],
) -> PersonOut:
    """Create the very first Steward. Open until one exists, then permanently 409.

    Self-hosted instances are stood up by the Steward themselves, so there is no setup
    code to fetch from a log.
    """
    _enforce_rate_limit(request, "bootstrap")
    if _steward_exists(db):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_ALREADY_SET_UP)

    person = Person(
        display_name=payload.display_name,
        is_steward=True,
        password_hash=hash_password(payload.password),
        email=payload.email,
    )
    db.add(person)
    db.flush()

    # The check above and this insert share one transaction, but SQLite gives no unique
    # index over "is_steward is true", so two simultaneous setup requests could both pass
    # the check. Re-counting after the flush catches the loser and rolls it back.
    stewards = db.execute(
        select(func.count()).select_from(Person).where(Person.is_steward.is_(True))
    ).scalar_one()
    if stewards > 1:
        db.rollback()
        logger.warning("Concurrent bootstrap refused; a Steward already existed")
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_ALREADY_SET_UP)

    db.commit()
    logger.info("Bootstrapped the first Steward %s", person.id)
    return _sign_in(db, response, person, user_agent=request.headers.get("user-agent"))


@router.post("/login")
def login(
    payload: LoginIn,
    request: Request,
    response: Response,
    db: Annotated[Session, Depends(get_session)],
) -> PersonOut:
    _enforce_rate_limit(request, "login")

    person = db.execute(
        select(Person).where(
            Person.display_name == payload.display_name,
            Person.is_steward.is_(True),
            # A removed Steward keeps `password_hash` and `is_steward` so `restore_person` is a
            # true undo — which means this query is the only thing stopping them signing back
            # in. Filtered here rather than after the fetch so the unknown-name and
            # removed-person branches stay indistinguishable, and the dummy-hash timing
            # equalisation below still holds.
            Person.removed_at.is_(None),
        )
    ).scalar_one_or_none()

    # Verified unconditionally: the dummy-hash path in `verify_password` keeps the
    # unknown-name and wrong-password branches the same cost, so timing is no oracle.
    stored_hash = person.password_hash if person is not None else None
    if not verify_password(stored_hash, payload.password) or person is None:
        logger.info("Rejected a password login")
        raise HTTPException(status_code=401, detail=_BAD_CREDENTIALS)

    if person.password_hash is not None and needs_rehash(person.password_hash):
        person.password_hash = hash_password(payload.password)
        db.commit()
        logger.info("Re-hashed the password for person %s under the current policy", person.id)

    return _sign_in(db, response, person, user_agent=request.headers.get("user-agent"))


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    current: CurrentPersonDep,
    response: Response,
    db: Annotated[Session, Depends(get_session)],
) -> None:
    revoke_session(db, current.session)
    clear_session_cookie(response)


@router.get("/me")
def me(current: CurrentPersonDep) -> PersonOut:
    return PersonOut.model_validate(current.person)


@router.patch("/me")
def patch_me(
    payload: MePatch,
    current: CurrentPersonDep,
    db: Annotated[Session, Depends(get_session)],
) -> PersonOut:
    """The only self-service edit in v1: the optional email offered on the claim page.

    Only sent fields change, so a client that omits `email` leaves it alone; sending an
    explicit null clears it, which is how "actually, don't email me" works. The Steward's
    help-line phone follows the same set-only rule.
    """
    changed = False
    if "email" in payload.model_fields_set:
        current.person.email = payload.email
        changed = True
    if "phone" in payload.model_fields_set:
        current.person.phone = payload.phone
        changed = True
    if changed:
        db.commit()
        logger.info("Updated contact details on person %s", current.person.id)
    return PersonOut.model_validate(current.person)


@router.get("/help-contact")
def help_contact(db: Annotated[Session, Depends(get_session)]) -> HelpContactOut:
    """The name and number the elder-facing help footer shows.

    Public, deliberately: `/needs-link` (`decideBootRoute`'s landing for a session that is
    gone — expired, or a Steward's revoke) is the one screen that most needs this and is by
    definition the one screen where the visitor has no valid session to send. Requiring one
    made the footer 401 silently right where a kind explanation matters most — found by
    `edge-states.spec.ts`'s revoked-device test. Not a new leak either way: `/auth/claim`
    already hands the same steward_name to any stranger holding any token, valid or not
    (`_steward_name` below), and this reads no `current` — the answer is the same for
    everyone regardless of who is asking.
    """
    steward_name, phone = people_service.help_contact(db)
    return HelpContactOut(steward_name=steward_name, phone=phone)


def _steward_name(db: Session) -> str:
    """Whose name the claim page tells people to ask for a new link.

    The same Steward the help footer names — resolved by `people/service.py::help_contact`
    so a screen, a claim page and an email never disagree about who to ask.
    """
    return people_service.help_contact(db)[0]


def _journal_for_claim(db: Session, token: LinkToken, person: Person) -> Journal | None:
    """The journal this link is about: the person's own for a claim, the invited one for
    an invite."""
    if token.purpose is LinkPurpose.claim:
        return (
            db.execute(select(Journal).where(Journal.journaler_person_id == person.id))
            .scalars()
            .first()
        )
    journal_id = token.grant_payload.get("journal_id")
    return db.get(Journal, journal_id) if journal_id else None


@router.post("/claim", response_model=ClaimOut, responses={400: {"model": ClaimUnusableOut}})
def claim(
    payload: ClaimIn,
    request: Request,
    response: Response,
    db: Annotated[Session, Depends(get_session)],
) -> ClaimOut | JSONResponse:
    """Turn a single-use link into a durable device session. No password is ever typed.

    Redemption and session creation share one transaction: if the session insert fails,
    the `used_at` stamp rolls back with it rather than killing a person's only link.
    """
    limit = RateLimit(
        max_attempts=get_settings().claim_attempts_per_hour, window=timedelta(hours=1)
    )
    if not limiter.check(client_bucket(request, "claim"), limit):
        logger.warning("Rate-limited a claim attempt")
        raise HTTPException(status_code=429, detail=_TOO_MANY_ATTEMPTS)

    try:
        token = redeem_link(db, payload.token)
    except LinkUnusableError:
        # Unknown, used, and expired are one outcome — the page copy is kind either way.
        return JSONResponse(
            status_code=400,
            content=ClaimUnusableOut(steward_name=_steward_name(db)).model_dump(),
        )

    person = people_service.get_person(db, token.person_id)
    if person.removed_at is not None:
        # `remove_person` burns every unused link, so a live token for a removed person should
        # be unreachable — but `redeem_link` has already stamped `used_at` by the time we get
        # here, and minting a session for somebody the Steward removed is the one outcome this
        # route must never produce. Answered as "unusable", the same kind copy an expired link
        # gets: there is nothing an elder holding the wrong link can act on in the difference.
        logger.warning("Refused a claim for removed person %s", person.id)
        return JSONResponse(
            status_code=400,
            content=ClaimUnusableOut(steward_name=_steward_name(db)).model_dump(),
        )

    journal = _journal_for_claim(db, token, person)

    if token.purpose is LinkPurpose.invite and journal is not None:
        # Normally `create_viewer` already did this at invite time; re-applying is an
        # idempotent top-up, not the primary path.
        people_service.grant_viewer(
            db,
            journal_id=journal.id,
            person_id=person.id,
            audience_ids=token.grant_payload.get("audience_ids", []),
        )

    # The browser redeeming this link may already be signed in — a Viewer given a journal of
    # their own is the case this exists for (`FUTURE-IDEAS.md` item 1). Its cookie is about to
    # be overwritten either way, so that row becomes unreachable; without this it also stays
    # *live*, and elder sessions never expire, so the Steward's device list grows a phantom
    # device per re-claim and phase 1's `has_live_device` keeps counting it.
    #
    # Resolved before `create_device_session` and before `set_session_cookie`: after either,
    # the cookie no longer names the row being replaced.
    #
    # Same person only. A different person's session on this browser is the shared-tablet case:
    # the SPA already handles the handover by wiping the mirror (`sync/session.ts::adoptIdentity`),
    # and signing somebody else out from inside a claim is not this route's decision to make.
    existing = resolve_current_person(request, db)
    returning = existing is not None and existing.person.id == person.id
    if returning and existing is not None:
        logger.info(
            "Claim replaced device session %s for person %s", existing.session.id, person.id
        )
        revoke_session(db, existing.session)

    _, raw_token = create_device_session(
        db, person, label=device_label(request.headers.get("user-agent"))
    )
    set_session_cookie(response, raw_token, is_steward=person.is_steward)

    is_journaler = token.purpose is LinkPurpose.claim
    journaler_name = None
    if not is_journaler and journal is not None:
        journaler = db.get(Person, journal.journaler_person_id)
        journaler_name = journaler.display_name if journaler is not None else None

    # Derived from what the *link* is for, not from what the person is. A `claim` link exists
    # because somebody is about to write, and returning "steward" for a Steward who also
    # writes greeted them as an administrator on the first screen they ever saw — the concrete
    # symptom `FUTURE-IDEAS.md` item 1 names.
    #
    # The one case where being a Steward still decides it is a claim link with no journal
    # behind it: that is the Steward's own device link, and there is nothing to write.
    if not is_journaler:
        role = "viewer"
    elif journal is None and person.is_steward:
        role = "steward"
    else:
        role = "journaler"

    return ClaimOut(
        role=role,
        person_name=person.display_name,
        journal_title=journal.title if journal is not None else "your journal",
        journaler_name=journaler_name,
        steward_name=_steward_name(db),
        returning=returning,
    )
