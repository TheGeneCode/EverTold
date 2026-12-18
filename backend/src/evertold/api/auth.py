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
    ForgotPasswordIn,
    ForgotPasswordOut,
    HelpContactOut,
    LoginIn,
    MePatch,
    PersonOut,
    ResetPasswordIn,
)
from evertold.auth.deps import CurrentPersonDep, is_recognised_browser, resolve_current_person
from evertold.auth.links import (
    LinkUnusableError,
    invalidate_unused_links,
    issue_link,
    redeem_link,
)
from evertold.auth.passwords import hash_password, needs_rehash, verify_password
from evertold.auth.ratelimit import RateLimit, client_bucket, limiter
from evertold.auth.sessions import (
    adopt_or_create_session,
    clear_session_cookie,
    device_label,
    revoke_session,
    set_device_cookie,
    set_session_cookie,
)
from evertold.auth.setup_code import setup_code_matches
from evertold.config import get_settings
from evertold.db import get_session
from evertold.mail.producers import enqueue_link_delivery
from evertold.mail.transport import get_transport
from evertold.models import Journal, LinkPurpose, LinkToken, Person, RevokeReason
from evertold.people import service as people_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["auth"])

_ALREADY_SET_UP = "Evertold is already set up."
# One message for a wrong password and for a name that does not exist: telling them apart
# would confirm which Steward names are real.
_BAD_CREDENTIALS = "That name and password don't match."
_WRONG_SETUP_CODE = (
    "That setup code isn't right. It's printed in the app's log (docker compose logs app)."
)
_TOO_MANY_ATTEMPTS = "Too many attempts. Please wait a few minutes and try again."
_REAUTH_FAILED = "That password isn't right, so your email wasn't changed."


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


def _enforce_password_reset_rate_limit(request: Request, prefix: str) -> None:
    """Mirrors `_enforce_rate_limit`, on its own setting: `/forgot` and `/reset` must not
    share a budget with login/bootstrap, and re-using `login_attempts_per_hour` would couple
    two features' tuning."""
    limit = RateLimit(
        max_attempts=get_settings().password_reset_attempts_per_hour, window=timedelta(hours=1)
    )
    if not limiter.check(client_bucket(request, prefix), limit):
        logger.warning("Rate-limited a %s attempt", prefix)
        raise HTTPException(status_code=429, detail=_TOO_MANY_ATTEMPTS)


def _sign_in(db: Session, request: Request, response: Response, person: Person) -> PersonOut:
    """Sign `person` in on the browser behind `request`, and put both cookies on `response`.

    Reuses this browser's existing row where there is one — see
    `auth/sessions.py::adopt_or_create_session`. The device cookie is re-set on every sign-in
    so its two-year window rolls forward for a browser in regular use.
    """
    _, raw_token, raw_device_key = adopt_or_create_session(
        db,
        person,
        label=device_label(request.headers.get("user-agent")),
        device_key=request.cookies.get(get_settings().device_cookie_name),
    )
    set_session_cookie(response, raw_token, is_steward=person.is_steward)
    set_device_cookie(response, raw_device_key)
    return PersonOut.model_validate(person)


@router.get("/status")
def auth_status(
    request: Request,
    db: Annotated[Session, Depends(get_session)],
) -> AuthStatusOut:
    """Never 401s — the SPA calls this before it knows anything about the instance."""
    return AuthStatusOut(
        setup_complete=people_service.steward_exists(db),
        signed_in=resolve_current_person(request, db) is not None,
    )


@router.post("/bootstrap")
def bootstrap(
    payload: BootstrapIn,
    request: Request,
    response: Response,
    db: Annotated[Session, Depends(get_session)],
) -> PersonOut:
    """Create the very first Steward. Needs the setup code, then is permanently 409.

    Over the public tunnel this route is reachable before anyone has set up the instance, so
    the first stranger to POST would otherwise become the Steward. The code is
    `EVERTOLD_SETUP_CODE` or one minted into the data dir and logged on boot
    (`auth/setup_code.py`). Order: rate limit, 409 if already set up (never revealing whether
    a code was right), then 403 on a wrong code.
    """
    _enforce_rate_limit(request, "bootstrap")
    if people_service.steward_exists(db):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_ALREADY_SET_UP)
    if not setup_code_matches(payload.setup_code):
        logger.warning("Refused a bootstrap with a wrong setup code")
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=_WRONG_SETUP_CODE)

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
    return _sign_in(db, request, response, person)


@router.post("/login")
def login(
    payload: LoginIn,
    request: Request,
    response: Response,
    db: Annotated[Session, Depends(get_session)],
) -> PersonOut:
    _enforce_rate_limit(request, "login")
    account_limit = RateLimit(
        max_attempts=get_settings().login_failures_per_account_per_hour,
        window=timedelta(hours=1),
    )
    account_bucket = f"login:account:{payload.display_name}"
    if limiter.blocked(account_bucket, account_limit):
        logger.warning("Login refused: per-account failure ceiling reached")
        raise HTTPException(status_code=429, detail=_TOO_MANY_ATTEMPTS)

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
        limiter.record(account_bucket, account_limit)
        logger.info("Rejected a password login")
        raise HTTPException(status_code=401, detail=_BAD_CREDENTIALS)

    if person.password_hash is not None and needs_rehash(person.password_hash):
        person.password_hash = hash_password(payload.password)
        db.commit()
        logger.info("Re-hashed the password for person %s under the current policy", person.id)

    return _sign_in(db, request, response, person)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    current: CurrentPersonDep,
    response: Response,
    db: Annotated[Session, Depends(get_session)],
) -> None:
    revoke_session(db, current.session, reason=RevokeReason.signed_out)
    clear_session_cookie(response)


@router.get("/me")
def me(current: CurrentPersonDep) -> PersonOut:
    return PersonOut.model_validate(current.person)


@router.patch("/me")
def patch_me(
    payload: MePatch,
    request: Request,
    current: CurrentPersonDep,
    db: Annotated[Session, Depends(get_session)],
) -> PersonOut:
    """The only self-service edit in v1: the optional email offered on the claim page.

    Only sent fields change, so a client that omits `email` leaves it alone; sending an
    explicit null clears it, which is how "actually, don't email me" works. The Steward's
    help-line phone follows the same set-only rule.

    A Steward *changing* their email must re-enter their password: `/forgot`
    mails a reset link to that address, so a stolen session that could rewrite it could take
    the account over. Re-sending the unchanged address (the autosave fires on blur) and phone
    edits need no password; non-Stewards have none, so `current_password` is ignored for them.
    """
    person = current.person
    if "email" in payload.model_fields_set and person.is_steward and payload.email != person.email:
        # Its own bucket, not `login`'s: a Steward fumbling Settings must not lock themselves
        # out of signing in — and without a limit this route would be a password oracle for a
        # stolen session.
        _enforce_rate_limit(request, "reauth")
        # `verify_password(None, ...)` runs the dummy hash, so a Steward row with no
        # `password_hash` (should not exist) fails closed in the same time as a wrong password.
        if not verify_password(person.password_hash, payload.current_password or ""):
            logger.warning(
                "Refused an email change for Steward %s: password check failed", person.id
            )
            raise HTTPException(status_code=403, detail=_REAUTH_FAILED)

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


_RESET_UNUSABLE = "That link can't be used."


@router.post("/forgot", status_code=status.HTTP_202_ACCEPTED)
def forgot_password(
    payload: ForgotPasswordIn,
    request: Request,
    db: Annotated[Session, Depends(get_session)],
) -> ForgotPasswordOut:
    """Request a password-reset link. Always answers the same way.

    No caller — including one who typed a real Steward's name — learns from this response
    whether that name matched, whether the match has an email on file, or whether mail is
    configured. All three are folded into one silent no-op, the same "one outcome, several
    causes" shape `LinkUnusableError` already uses for claim.
    """
    _enforce_password_reset_rate_limit(request, "forgot")

    # `Person.display_name` carries no uniqueness constraint (models/people.py), so nothing
    # stops two live Stewards sharing a name. `.limit(1)` keeps this a same-shape 202 no
    # matter how many rows match: unbounded, `scalar_one_or_none()` raises
    # `MultipleResultsFound` on a duplicate — an unhandled 500 that would itself be an
    # oracle (and a crash), defeating the one point of this route. QA-found.
    person = db.execute(
        select(Person)
        .where(
            Person.display_name == payload.display_name,
            Person.is_steward.is_(True),
            Person.removed_at.is_(None),
        )
        .limit(1)
    ).scalar_one_or_none()

    if person is not None and person.email and get_transport() is not None:
        issued = issue_link(
            db,
            person=person,
            purpose=LinkPurpose.password_reset,
            created_by=person,
            emailable=True,
        )
        enqueue_link_delivery(
            db, person=person, issued=issued, journaler_display_name=person.display_name
        )
        logger.info("Queued a password-reset link for person %s", person.id)

    return ForgotPasswordOut()


@router.post("/reset")
def reset_password(
    payload: ResetPasswordIn,
    request: Request,
    response: Response,
    db: Annotated[Session, Depends(get_session)],
) -> PersonOut:
    """Redeem a password-reset link: set the new password, revoke every other live session
    for this Steward, and sign this browser in — the same shape `claim()` returns.

    A reset is the recovery path after a suspected compromise, so every unused
    claim/invite/reset link for this person dies with it.

    Every rejection (unknown/used/expired token, a token of the wrong purpose, or a person
    who is no longer a live Steward) answers the same `400` with `_RESET_UNUSABLE` — nothing
    here may tell an unauthenticated caller which case occurred.
    """
    _enforce_password_reset_rate_limit(request, "reset")

    try:
        token = redeem_link(db, payload.token)
    except LinkUnusableError as exc:
        raise HTTPException(status_code=400, detail=_RESET_UNUSABLE) from exc

    person = people_service.get_person(db, token.person_id)
    if (
        token.purpose is not LinkPurpose.password_reset
        or not person.is_steward
        or person.removed_at is not None
    ):
        # `redeem_link` already stamped `used_at` on the (uncommitted) session; raising
        # here rolls that stamp back with the rest of the transaction on teardown, exactly
        # as `redeem_link`'s own docstring describes for a failed caller-side mint. The
        # token is not "spent for nothing" — it was never valid for this route to begin
        # with.
        logger.warning("Rejected a reset redemption for the wrong purpose or person")
        raise HTTPException(status_code=400, detail=_RESET_UNUSABLE)

    # Set before any commit happens below, so the first commit that fires (the loop's, or
    # `_sign_in`'s if there are no other live devices) durably ties the new password to the
    # now-consumed token in one transaction — see `redeem_link`'s docstring.
    person.password_hash = hash_password(payload.password)
    burned = invalidate_unused_links(db, person_id=person.id)

    for device in people_service.list_devices(db, person.id):
        # Same idiom `people/service.py::remove_person` uses: `revoke_session` commits per
        # call and is idempotent. User decision (2026-09-03): a reset revokes every other
        # live session, because it is also the recovery path after a suspected compromise.
        # `password_reset` is an adoptable reason (`auth/sessions.py::ADOPTABLE_REASONS`), so
        # the `_sign_in` below immediately re-adopts the resetting browser's own row — one row
        # for the Steward — while every other device stays revoked and locked out.
        revoke_session(db, device, reason=RevokeReason.password_reset)

    logger.info(
        "Password reset for Steward %s; other sessions revoked, %d unused links burned",
        person.id,
        burned,
    )
    return _sign_in(db, request, response, person)


@router.get("/help-contact")
def help_contact(request: Request, db: Annotated[Session, Depends(get_session)]) -> HelpContactOut:
    """The name and number the elder-facing help footer shows.

    The route is public, because `/needs-link` (`decideBootRoute`'s landing for a session
    that is gone — expired, or a Steward's revoke) is the one screen that most needs it and
    is by definition a screen where the visitor has no valid session to send. The **name**
    goes to anyone: `/auth/claim` already hands the same steward_name to any stranger
    (`_steward_name` below). The **phone** goes only to a recognised browser (one that has
    held a session here, live or not — see `is_recognised_browser`), so a stranger scanning
    instances cannot harvest a family member's number.
    """
    steward_name, phone = people_service.help_contact(db)
    phone = phone if is_recognised_browser(request, db) else None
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

    if token.purpose not in (LinkPurpose.claim, LinkPurpose.invite):
        # A reset link redeemed here would sign the Steward in without ever changing the
        # password — the reset's revocations would never run. Same kind 400 as
        # any unusable link. `get_session` closes without committing, so the `used_at` stamp
        # rolls back with the request (as it does for the removed-person branch above) and
        # the reset link stays usable on `/reset` for its real owner.
        logger.warning("Refused a claim redemption of a %s link", token.purpose.value)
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
    # their own is the case this exists for
    # (`plans/complete/15 - multi-role-people/`). Resolved BEFORE any cookie is written:
    # afterwards the cookie no longer names the row being replaced.
    #
    # Same person only. A different person's session on this browser is the shared-tablet
    # case: the SPA already handles the handover by wiping the mirror
    # (`sync/session.ts::adoptIdentity`), and signing somebody else out from inside a claim is
    # not this route's decision to make.
    existing = resolve_current_person(request, db)
    returning = existing is not None and existing.person.id == person.id

    _session, raw_token, raw_device_key = adopt_or_create_session(
        db,
        person,
        label=device_label(request.headers.get("user-agent")),
        device_key=request.cookies.get(get_settings().device_cookie_name),
    )

    # Adoption usually IS the replacement — same browser, same person, same row, rotated in
    # place. The guard is for the case where the two identifiers disagree: a browser that
    # signed in before device keys existed, or one whose keyed row a Steward revoked (and so
    # could not be adopted). Its old row is about to become unreachable when the cookie below
    # is overwritten, and elder sessions never expire, so leaving it live would grow the
    # Steward's device list a phantom — the phantom-device bug (one `device_session` row per
    # sign-in, not per device).
    #
    # `_session.id` is the load-bearing half of the condition: without it, a claim on a
    # browser whose row was just adopted would revoke the very row it is about to hand back,
    # and the elder would land on `/needs-link` holding a dead cookie.
    if returning and existing is not None and existing.session.id != _session.id:
        # `existing.session` was loaded by `resolve_current_person` before
        # `adopt_or_create_session` ran (and possibly committed) above; `evertold.db` builds
        # its sessionmaker with `expire_on_commit=False`, so nothing has refreshed this
        # object since. A Steward's revoke of this exact row landing in that gap must not be
        # clobbered back to `claim_replaced` — refresh from the database first, so
        # `revoke_session`'s own idempotency check (`revoked_at is None`) sees the row's true
        # current state rather than the stale snapshot read earlier in this request.
        # QA-found (device-session-per-browser phase 4).
        db.refresh(existing.session)
        if existing.session.revoked_at is None:
            logger.info(
                "Claim replaced device session %s for person %s", existing.session.id, person.id
            )
            revoke_session(db, existing.session, reason=RevokeReason.claim_replaced)

    set_session_cookie(response, raw_token, is_steward=person.is_steward)
    set_device_cookie(response, raw_device_key)

    is_journaler = token.purpose is LinkPurpose.claim
    journaler_name = None
    if not is_journaler and journal is not None:
        journaler = db.get(Person, journal.journaler_person_id)
        journaler_name = journaler.display_name if journaler is not None else None

    # Derived from what the *link* is for, not from what the person is. A `claim` link exists
    # because somebody is about to write, and returning "steward" for a Steward who also
    # writes greeted them as an administrator on the first screen they ever saw — the concrete
    # symptom `plans/complete/15 - multi-role-people/` names.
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
