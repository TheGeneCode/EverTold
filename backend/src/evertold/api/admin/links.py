"""Steward administration of claim/invite links: list, re-issue, email, QR.

`issued_link_out` lives here because it is the one response that carries a raw token; the
people routes that mint a link alongside a person import it rather than re-deriving it.
"""

import io
import logging
from typing import Annotated

import segno
from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.orm import Session

from evertold.api.schemas import (
    IssuedLinkOut,
    LinkOut,
    LinkReissueIn,
    LinkSendIn,
    LinkSendOut,
    QrIn,
)
from evertold.auth.deps import StewardDep
from evertold.auth.links import IssuedLink, issue_link, link_state, links_for
from evertold.db import get_session
from evertold.mail.producers import enqueue_link_delivery
from evertold.mail.transport import get_transport
from evertold.models import Grant, Journal, LinkPurpose, LinkToken, Person
from evertold.people import service

logger = logging.getLogger(__name__)

router = APIRouter()

DbDep = Annotated[Session, Depends(get_session)]


def issued_link_out(issued: IssuedLink) -> IssuedLinkOut:
    """The one and only response that carries a raw token.

    `LinkOut` deliberately has no `url` field: a raw token exists exactly once, at issue
    time. If a Steward loses it they re-issue, which kills the old one. Do not "helpfully"
    add the URL to the listing.
    """
    return IssuedLinkOut(
        id=issued.token.id,
        purpose=issued.token.purpose,
        url=issued.url,
        expires_at=issued.token.expires_at,
    )


def _link_out(token: LinkToken) -> LinkOut:
    return LinkOut(
        id=token.id,
        purpose=token.purpose,
        state=link_state(token),
        created_at=token.created_at,
        expires_at=token.expires_at,
        used_at=token.used_at,
    )


def _journaler_display_name_for_link(db: Session, person: Person, purpose: LinkPurpose) -> str:
    """Whose name the link's mail names as the journal owner.

    For a claim it is the person themself — they are about to become the journaler. For an
    invite it is the journaler of the journal in the person's first `Grant`, falling back to
    the person's own name when there is no grant yet: an invite composed before the viewer's
    grants are finished is a legitimate mid-setup state, not an error worth blocking on.
    """
    if purpose is LinkPurpose.claim:
        return person.display_name
    grant = db.query(Grant).filter(Grant.person_id == person.id).first()
    if grant is None:
        return person.display_name
    journal = db.get(Journal, grant.journal_id)
    # A dangling grant should be unreachable under the no-hard-delete invariant, but a mid-mail
    # 500 is a worse failure than falling back to the same "no grant yet" behaviour above.
    if journal is None:
        return person.display_name
    return journal.journaler_display_name


# --- links ----------------------------------------------------------------------------


@router.get("/people/{person_id}/links")
def list_links(person_id: str, db: DbDep) -> list[LinkOut]:
    service.get_person(db, person_id)
    return [_link_out(token) for token in links_for(db, person_id)]


@router.post("/people/{person_id}/links", status_code=status.HTTP_201_CREATED)
def reissue_link(
    person_id: str, payload: LinkReissueIn, current: StewardDep, db: DbDep
) -> IssuedLinkOut:
    """Re-issue a link, which kills every prior unused link of the same purpose."""
    person = service.get_person(db, person_id)
    grant_payload = None
    if LinkPurpose(payload.purpose) is LinkPurpose.invite:
        previous = next(
            (
                token
                for token in links_for(db, person_id)
                if token.purpose is LinkPurpose.invite and token.grant_payload
            ),
            None,
        )
        grant_payload = dict(previous.grant_payload) if previous is not None else None
    issued = issue_link(
        db,
        person=person,
        purpose=LinkPurpose(payload.purpose),
        created_by=current.person,
        grant_payload=grant_payload,
    )
    return issued_link_out(issued)


@router.post("/people/{person_id}/links/send", status_code=status.HTTP_202_ACCEPTED)
def send_link_by_email(
    person_id: str, payload: LinkSendIn, current: StewardDep, db: DbDep
) -> LinkSendOut:
    """Mint a fresh link and queue it to this person's address.

    Always issues a **new** link rather than re-sending an existing one: the raw token exists
    only in `issue_link`'s return value and is never stored, so there is nothing to re-send.
    That is also the safer behaviour — `issue_link` invalidates the person's prior unused links
    of the same purpose, so an address typed wrong yesterday cannot still be holding a live
    link today.

    202, not 201: the mail is queued, not sent. The Steward sees its state on /admin/email.
    """
    person = service.get_person(db, person_id)
    if not person.email:
        raise HTTPException(
            status_code=409,
            detail=f"We don't have an email address for {person.display_name} yet.",
        )
    if get_transport() is None:
        # Checked before minting: `issue_link` invalidates the person's prior unused link of
        # this purpose, and `enqueue` is already a no-op with no transport — a 202 here would
        # be a lie, and burning their existing link for nothing would make it worse.
        raise HTTPException(status_code=503, detail="Email isn't set up on this server yet.")

    purpose = LinkPurpose(payload.purpose)
    journaler_display_name = _journaler_display_name_for_link(db, person, purpose)
    issued = issue_link(
        db, person=person, purpose=purpose, created_by=current.person, emailable=True
    )
    job = enqueue_link_delivery(
        db, person=person, issued=issued, journaler_display_name=journaler_display_name
    )
    logger.info(
        "Steward %s queued a %s link email to person %s",
        current.person.id,
        purpose.value,
        person_id,
    )
    return LinkSendOut(queued=job is not None, to=person.email, link_state=link_state(issued.token))


@router.post("/links/qr")
def link_qr(payload: QrIn) -> Response:
    """Render a claim URL as an SVG QR code.

    The URL arrives in a POST **body**, not a path or query parameter, because it contains
    the raw token in its fragment; a request line would put it in the access log, which is
    the exact thing the fragment design avoids. `no-store` keeps it out of shared caches.
    """
    try:
        qr = segno.make(payload.url, error="m")
    except segno.DataOverflowError as error:
        # `QrIn.url` bounds *character* count (2048); a byte-heavy unicode string well
        # under that cap can still exceed a QR code's data capacity (UTF-8 encodes each
        # non-ASCII character as multiple bytes). Uncaught, this was an unhandled 500 —
        # QA found it with a unicode string far short of the length cap.
        logger.info("Rejected a URL too large to encode as a QR code")
        raise HTTPException(
            status_code=422, detail="That link is too long to turn into a QR code."
        ) from error
    buffer = io.BytesIO()
    qr.save(buffer, kind="svg", scale=8, dark="#1f2937", light=None)
    return Response(
        content=buffer.getvalue(),
        media_type="image/svg+xml",
        headers={"Cache-Control": "no-store"},
    )
