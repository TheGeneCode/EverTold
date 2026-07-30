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
    FanoutComposeIn,
    FanoutComposeOut,
    IssuedLinkOut,
    JournalOut,
    LifeFactCreate,
    LifeFactOut,
    LifeFactPatch,
    LinkOut,
    LinkReissueIn,
    NewJournalerIn,
    NewPersonOut,
    NewViewerIn,
    PromptComposeIn,
    PromptOut,
    PromptPreviewIn,
    PromptPreviewOut,
    PromptReorderIn,
    QrIn,
)
from evertold.auth.deps import StewardDep, get_current_steward
from evertold.auth.links import IssuedLink, issue_link, link_state, links_for
from evertold.auth.sessions import revoke_session
from evertold.db import get_session
from evertold.facts import service as facts_service
from evertold.journals import service as journals_service
from evertold.models import Grant, Journal, LinkPurpose, LinkToken, Person
from evertold.people import service
from evertold.prompts import service as prompts_service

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


# --- prompts --------------------------------------------------------------------------
#
# The Steward's control panel over a journal's question pile. It exists because the elder
# never manages anything: curating what gets asked is the Steward's job, and they write into
# *someone else's* journal, which the journaler-only sync push path forbids on purpose.
#
# Every write below therefore passes the journal's own `journaler_person_id` as the service's
# `person_id` — satisfying the same `_require_journaler` guard a Journaler's own write goes
# through, rather than adding a Steward bypass inside the domain service — while
# `author_person_id` records who actually wrote the question.


def _prompt_journal(db: Session, prompt_id: str) -> Journal:
    """The journal a prompt belongs to, for the per-prompt routes below."""
    return prompts_service.journal_for_prompt(db, prompt_id)


@router.get("/journals/{journal_id}/prompts")
def list_journal_prompts(journal_id: str, db: DbDep) -> list[PromptOut]:
    """The full pile in every state — offered, answered, skipped and snoozed included.

    Deliberately not `list_pile`: that one answers "what is this elder still waiting to be
    asked", which is the Journaler's question, not the Steward's.
    """
    service.get_journal(db, journal_id)
    prompts = prompts_service.list_all_prompts(db, journal_id)
    return [PromptOut.model_validate(prompt) for prompt in prompts]


@router.post("/journals/{journal_id}/prompts", status_code=status.HTTP_201_CREATED)
def compose_journal_prompt(
    journal_id: str, payload: PromptComposeIn, current: StewardDep, db: DbDep
) -> PromptOut:
    """Add a custom question to a journal's pile on the Steward's behalf."""
    journal = service.get_journal(db, journal_id)
    prompt = prompts_service.compose_custom(
        db,
        journal.journaler_person_id,
        journal_id,
        text=payload.text,
        author_person_id=current.person.id,
    )
    logger.info(
        "Steward %s composed prompt %s in journal %s", current.person.id, prompt.id, journal_id
    )
    return PromptOut.model_validate(prompt)


@router.post("/journals/{journal_id}/prompts/preview")
def preview_journal_prompt(
    journal_id: str, payload: PromptPreviewIn, db: DbDep
) -> PromptPreviewOut:
    """What this template would queue into the elder's pile — count and exact questions.

    Read-only: nothing is written, so the Steward can watch the preview update as they type.
    Online-only by design, like its Journaler twin (see `api/prompts.py`'s module docstring).
    """
    service.get_journal(db, journal_id)
    preview = prompts_service.preview_fanout(db, journal_id, template_text=payload.template_text)
    return PromptPreviewOut.from_preview(preview)


@router.post("/journals/{journal_id}/prompts/fanout", status_code=status.HTTP_201_CREATED)
def compose_journal_fanout(
    journal_id: str, payload: FanoutComposeIn, current: StewardDep, db: DbDep
) -> FanoutComposeOut:
    """Queue one question per collection member into a journal, on the Steward's behalf.

    Writes as the journaler and records the real author, the same rule the composing route
    above documents. All the questions land in one transaction, or none of them do.
    """
    journal = service.get_journal(db, journal_id)
    composed = prompts_service.compose_fanout(
        db,
        journal.journaler_person_id,
        journal_id,
        template_text=payload.template_text,
        author_person_id=current.person.id,
    )
    logger.info(
        "Steward %s composed %d fan-out question(s) in journal %s",
        current.person.id,
        len(composed),
        journal_id,
    )
    return FanoutComposeOut.from_prompts(composed)


@router.patch("/prompts/{prompt_id}")
def reorder_journal_prompt(prompt_id: str, payload: PromptReorderIn, db: DbDep) -> PromptOut:
    """Move a custom question within the pile. Reservoir questions cannot be reordered (409)."""
    journal = _prompt_journal(db, prompt_id)
    prompt = prompts_service.reorder_custom(
        db, journal.journaler_person_id, journal.id, prompt_id, position=payload.position
    )
    return PromptOut.model_validate(prompt)


@router.post("/prompts/{prompt_id}/retire")
def retire_journal_prompt(prompt_id: str, db: DbDep) -> PromptOut:
    """Retire a question to the 30-day trash. Soft delete, idempotent, never destructive."""
    journal = _prompt_journal(db, prompt_id)
    prompt = prompts_service.retire_prompt(db, journal.journaler_person_id, journal.id, prompt_id)
    return PromptOut.model_validate(prompt)


# --- life facts -----------------------------------------------------------------------
#
# The Steward's panel over a journal's life facts and its suggestion inbox. As with prompts,
# every write passes the journal's own `journaler_person_id` as the service's `person_id` —
# satisfying the same `_require_journaler` guard rather than a Steward bypass in the domain
# service. A Steward-created fact carries `suggested_by_person_id=None`: the Steward is
# recording it directly, not proposing it as a family member would.


def _fact_journal(db: Session, fact_id: str) -> Journal:
    """The journal a fact belongs to, for the per-fact admin routes below."""
    return facts_service.journal_for_fact(db, fact_id)


@router.get("/journals/{journal_id}/facts")
def list_journal_facts(journal_id: str, db: DbDep) -> list[LifeFactOut]:
    """Every live fact in a journal, suggestions included, for the Steward's panel + inbox."""
    service.get_journal(db, journal_id)
    facts = facts_service.list_facts(db, journal_id, include_suggested=True)
    return [LifeFactOut.model_validate(fact) for fact in facts]


@router.post("/journals/{journal_id}/facts", status_code=status.HTTP_201_CREATED)
def create_journal_fact(journal_id: str, payload: LifeFactCreate, db: DbDep) -> LifeFactOut:
    """Record a fact into a journal on the Steward's behalf (a singleton role upserts)."""
    journal = service.get_journal(db, journal_id)
    fact = facts_service.upsert_fact(
        db,
        journal.journaler_person_id,
        journal_id,
        kind=payload.kind,
        name=payload.name,
        role=payload.role,
        relation=payload.relation,
        birth_year=payload.birth_year,
        death_year=payload.death_year,
        start_year=payload.start_year,
        end_year=payload.end_year,
        details=payload.details,
        suggested_by_person_id=None,
    )
    return LifeFactOut.model_validate(fact)


@router.patch("/facts/{fact_id}")
def patch_journal_fact(fact_id: str, payload: LifeFactPatch, db: DbDep) -> LifeFactOut:
    """Edit a fact on the Steward's behalf. Set-only, like the journaler route."""
    journal = _fact_journal(db, fact_id)
    fact = facts_service.update_fact(
        db,
        journal.journaler_person_id,
        journal.id,
        fact_id,
        fields=payload.model_dump(exclude_unset=True),
    )
    return LifeFactOut.model_validate(fact)


@router.post("/facts/{fact_id}/confirm")
def confirm_journal_fact(fact_id: str, db: DbDep) -> LifeFactOut:
    """Confirm a suggested fact, turning it into one that can personalize prompts. Idempotent."""
    journal = _fact_journal(db, fact_id)
    fact = facts_service.confirm_fact(db, journal.journaler_person_id, journal.id, fact_id)
    return LifeFactOut.model_validate(fact)


@router.post("/facts/{fact_id}/trash")
def trash_journal_fact(fact_id: str, db: DbDep) -> LifeFactOut:
    """Retire a fact to the 30-day trash. Soft delete, idempotent, never destructive."""
    journal = _fact_journal(db, fact_id)
    fact = facts_service.trash_fact(db, journal.journaler_person_id, journal.id, fact_id)
    return LifeFactOut.model_validate(fact)


# --- cadence --------------------------------------------------------------------------


@router.get("/journals/{journal_id}")
def get_journal(journal_id: str, db: DbDep) -> JournalOut:
    """One journal's settings, so the admin cadence control can render its current value.

    `GET /journals` is scoped to journals the caller *writes or is granted* — which is never
    true of a Steward, who administers everyone's journal and reads none of them. Without
    this the cadence radio group would have nothing to pre-select.
    """
    return JournalOut.model_validate(service.get_journal(db, journal_id))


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
