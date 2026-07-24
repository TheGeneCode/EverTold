"""Steward-only administration: people, links, devices, and audiences.

`get_current_steward` is declared on the **router**, not on individual routes, so a future
endpoint added here cannot forget the privilege check.

A Journaler or Viewer hitting these routes gets 403 rather than 404: they are already known
to be signed in, so there is nothing to hide by pretending the route does not exist. That is
the opposite of the entry rules, where invisibility must look like nonexistence.
"""

import io
import logging
from typing import Annotated

import segno
from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.orm import Session

from evertold.api.schemas import (
    AdminPersonOut,
    AudienceCreate,
    AudienceOut,
    AudiencePatch,
    CadenceUpdate,
    DefaultAudienceUpdate,
    DeviceOut,
    IssuedLinkOut,
    JournalOut,
    LinkOut,
    LinkReissueIn,
    NewJournalerIn,
    NewPersonOut,
    NewViewerIn,
    QrIn,
)
from evertold.auth.deps import StewardDep, get_current_steward
from evertold.auth.links import IssuedLink, issue_link, link_state, links_for
from evertold.auth.sessions import revoke_session
from evertold.db import get_session
from evertold.journals import service as journals_service
from evertold.models import Grant, Journal, LinkPurpose, LinkToken, Person
from evertold.people import service

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/admin",
    tags=["admin"],
    dependencies=[Depends(get_current_steward)],
)

DbDep = Annotated[Session, Depends(get_session)]


def _issued_link_out(issued: IssuedLink) -> IssuedLinkOut:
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


def _audience_out(db: Session, audience_id: str) -> AudienceOut:
    audience = service.get_audience(db, audience_id)
    journal = service.get_journal(db, audience.journal_id)
    return AudienceOut(
        id=audience.id,
        journal_id=audience.journal_id,
        name=audience.name,
        member_ids=list(service.audience_member_ids(db, audience.id)),
        is_default=journal.default_audience_id == audience.id,
    )


def _person_role(person: Person, *, owns_journal: bool) -> str:
    if person.is_steward:
        return "steward"
    return "journaler" if owns_journal else "viewer"


def _admin_person_out(db: Session, person: Person) -> AdminPersonOut:
    own_journal = db.query(Journal).filter(Journal.journaler_person_id == person.id).first()
    granted_journal_id = (
        db.query(Grant.journal_id).filter(Grant.person_id == person.id).limit(1).scalar()
    )
    links = links_for(db, person.id)
    return AdminPersonOut(
        id=person.id,
        display_name=person.display_name,
        is_steward=person.is_steward,
        email=person.email,
        role=_person_role(person, owns_journal=own_journal is not None),
        journal_id=own_journal.id if own_journal is not None else granted_journal_id,
        device_count=len(service.list_devices(db, person.id)),
        latest_link_state=link_state(links[0]) if links else None,
    )


# --- people ---------------------------------------------------------------------------


@router.get("/people")
def list_people(db: DbDep) -> list[AdminPersonOut]:
    return [_admin_person_out(db, person) for person in service.list_people(db)]


@router.post("/people/journaler", status_code=status.HTTP_201_CREATED)
def create_journaler(payload: NewJournalerIn, current: StewardDep, db: DbDep) -> NewPersonOut:
    person, _journal = service.create_journaler(
        db, display_name=payload.display_name, email=payload.email
    )
    issued = issue_link(db, person=person, purpose=LinkPurpose.claim, created_by=current.person)
    return NewPersonOut(person=_admin_person_out(db, person), link=_issued_link_out(issued))


@router.post("/people/viewer", status_code=status.HTTP_201_CREATED)
def create_viewer(payload: NewViewerIn, current: StewardDep, db: DbDep) -> NewPersonOut:
    person = service.create_viewer(
        db,
        display_name=payload.display_name,
        journal_id=payload.journal_id,
        audience_ids=payload.audience_ids,
        email=payload.email,
    )
    issued = issue_link(
        db,
        person=person,
        purpose=LinkPurpose.invite,
        created_by=current.person,
        grant_payload={
            "journal_id": payload.journal_id,
            "audience_ids": list(payload.audience_ids),
        },
    )
    return NewPersonOut(person=_admin_person_out(db, person), link=_issued_link_out(issued))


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
    if payload.purpose is LinkPurpose.invite:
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
        purpose=payload.purpose,
        created_by=current.person,
        grant_payload=grant_payload,
    )
    return _issued_link_out(issued)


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


# --- devices --------------------------------------------------------------------------


@router.get("/people/{person_id}/devices")
def list_devices(person_id: str, current: StewardDep, db: DbDep) -> list[DeviceOut]:
    service.get_person(db, person_id)
    return [
        DeviceOut(
            id=device.id,
            label=device.label,
            created_at=device.created_at,
            last_seen_at=device.last_seen_at,
            revoked_at=device.revoked_at,
            is_current=device.id == current.session.id,
        )
        for device in service.list_devices(db, person_id)
    ]


@router.delete("/devices/{device_session_id}")
def revoke_device(device_session_id: str, current: StewardDep, db: DbDep) -> DeviceOut:
    """Revoke a device. Idempotent.

    A Steward killing a lost laptop from a second device is the normal case, so this does
    perform the revocation even when the target is the caller's own session — but the
    response flags `is_current` so the UI can warn about signing itself out.
    """
    device = service.get_device(db, device_session_id)
    is_current = device.id == current.session.id
    revoke_session(db, device)
    return DeviceOut(
        id=device.id,
        label=device.label,
        created_at=device.created_at,
        last_seen_at=device.last_seen_at,
        revoked_at=device.revoked_at,
        is_current=is_current,
    )


# --- audiences ------------------------------------------------------------------------


@router.get("/journals/{journal_id}/audiences")
def list_audiences(journal_id: str, db: DbDep) -> list[AudienceOut]:
    service.get_journal(db, journal_id)
    return [_audience_out(db, audience.id) for audience in service.list_audiences(db, journal_id)]


@router.post("/journals/{journal_id}/audiences", status_code=status.HTTP_201_CREATED)
def create_audience(journal_id: str, payload: AudienceCreate, db: DbDep) -> AudienceOut:
    audience = service.create_audience(db, journal_id=journal_id, name=payload.name)
    return _audience_out(db, audience.id)


@router.patch("/audiences/{audience_id}")
def patch_audience(audience_id: str, payload: AudiencePatch, db: DbDep) -> AudienceOut:
    """Rename and/or replace membership.

    Membership goes first: `set_audience_members` can fail with `InvalidAudienceError`
    (an ungranted person), and each service call commits independently. Renaming first
    would leave the name change committed even though the request as a whole reports
    400 — QA found exactly that partial-apply with the original ordering.
    """
    if payload.member_ids is not None:
        service.set_audience_members(db, audience_id=audience_id, person_ids=payload.member_ids)
    if payload.name is not None:
        service.rename_audience(db, audience_id=audience_id, name=payload.name)
    return _audience_out(db, audience_id)


@router.put("/journals/{journal_id}/default-audience")
def put_default_audience(journal_id: str, payload: DefaultAudienceUpdate, db: DbDep) -> JournalOut:
    journal = service.set_default_audience(
        db, journal_id=journal_id, audience_id=payload.audience_id
    )
    return JournalOut.model_validate(journal)


# --- cadence --------------------------------------------------------------------------


@router.patch("/journals/{journal_id}/cadence")
def patch_cadence(journal_id: str, payload: CadenceUpdate, db: DbDep) -> JournalOut:
    """Set how often this journal surfaces a question.

    Steward-only, like the rest of this router — the elder never touches their own schedule.
    `CadenceUpdate` has already rejected a bad timezone or a missing count for `every_n_days`
    (422); this only persists.
    """
    journal = journals_service.set_cadence(
        db,
        journal_id=journal_id,
        cadence=payload.cadence,
        cadence_n=payload.cadence_n,
        timezone=payload.timezone,
    )
    return JournalOut.model_validate(journal)
