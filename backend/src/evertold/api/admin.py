"""Steward-only administration: people, links, devices, and audiences.

`get_current_steward` is declared on the **router**, not on individual routes, so a future
endpoint added here cannot forget the privilege check.

A Journaler or Viewer hitting these routes gets 403 rather than 404: they are already known
to be signed in, so there is nothing to hide by pretending the route does not exist. That is
the opposite of the entry rules, where invisibility must look like nonexistence.
"""

import io
import logging
from dataclasses import asdict
from datetime import timedelta
from typing import Annotated

import segno
from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session

from evertold import paging
from evertold.api.schemas import (
    AdminContactPatch,
    AdminPersonOut,
    AttachmentIntegrityOut,
    AudienceCreate,
    AudienceOut,
    AudiencePatch,
    BackupStatusOut,
    BackupTargetOut,
    CadenceUpdate,
    DefaultAudienceUpdate,
    DeviceOut,
    DevicePatch,
    EmailJobOut,
    EmailStatusOut,
    FanoutComposeIn,
    FanoutComposeOut,
    GiveJournalIn,
    GivenJournalOut,
    GrantCreateIn,
    IssuedLinkOut,
    JournalOut,
    LifeFactCreate,
    LifeFactOut,
    LifeFactPatch,
    LinkOut,
    LinkReissueIn,
    LinkSendIn,
    LinkSendOut,
    NewJournalerIn,
    NewPersonOut,
    NewViewerIn,
    PersonGrantOut,
    PersonJournalOut,
    PromptComposeIn,
    PromptOut,
    PromptPageOut,
    PromptPreviewIn,
    PromptPreviewOut,
    PromptReorderIn,
    QrIn,
    RemovalImpactOut,
    SurfaceUpdate,
)
from evertold.attachments import integrity as attachment_integrity_service
from evertold.auth.deps import StewardDep, get_current_steward
from evertold.auth.links import IssuedLink, issue_link, link_state, links_for
from evertold.auth.sessions import revoke_session
from evertold.config import get_settings
from evertold.db import get_session
from evertold.facts import service as facts_service
from evertold.journals import service as journals_service
from evertold.mail import queue as mail_queue
from evertold.mail.prefs import TOGGLE_BY_KIND, all_preferences
from evertold.mail.producers import enqueue_link_delivery
from evertold.mail.transport import get_transport
from evertold.models import (
    EmailJob,
    EmailJobStatus,
    Grant,
    Journal,
    LinkPurpose,
    LinkToken,
    Person,
    RevokeReason,
)
from evertold.models.base import utcnow
from evertold.ops import backup_status as backup_status_service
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
        shared_entry_count=service.audience_shared_entry_count(db, audience.id),
    )


def _person_grants(db: Session, person_id: str) -> list[PersonGrantOut]:
    grants = service.list_grants(db, person_id)
    journals = {
        journal.id: journal
        for journal in db.query(Journal).filter(
            Journal.id.in_([grant.journal_id for grant in grants])
        )
    }
    return [
        PersonGrantOut(
            journal_id=journal.id,
            journal_title=journal.title,
            journaler_display_name=journal.journaler_display_name,
            journaler_person_id=journal.journaler_person_id,
        )
        for grant in grants
        # A dangling grant is unreachable under the FK, but a 500 on the Steward's people
        # screen is a worse failure than one missing row.
        if (journal := journals.get(grant.journal_id)) is not None
        # Retiring a journal (removing its journaler) already drops it from the viewer's own
        # journal list — journals/service.py::person_journals filters the same column — so the
        # Steward's grant list must agree, or it keeps showing access the viewer no longer has.
        and journal.retired_at is None
    ]


def _admin_person_out(db: Session, person: Person) -> AdminPersonOut:
    """A person as the Steward's screens see them — every relationship, not the first one.

    `service.person_journals` replaces both a `.first()` on the journal they write and a
    `.limit(1)` on their grants. Those two truncations were the whole of
    `plans/complete/15 - multi-role-people/`: a person with two relationships was displayed
    with one, so a Steward who also wrote a journal had no writer's screen anywhere in
    the admin surface.

    `role` and `journal_id` keep their historical meanings and are documented on the schema as
    the *primary* relationship. Do not "fix" them here — callers still read them, and phase 4
    of `plans/multi-role-people/` migrates those callers to `roles`/`journals` deliberately.
    """
    journals = service.person_journals(db, person.id)
    roles = service.person_roles(person, journals)
    written = next((entry for entry in journals if entry.relation == "writes"), None)
    links = links_for(db, person.id)
    return AdminPersonOut(
        id=person.id,
        display_name=person.display_name,
        is_steward=person.is_steward,
        email=person.email,
        roles=roles,
        journals=[
            PersonJournalOut(
                journal_id=entry.journal.id,
                journal_title=entry.journal.title,
                journaler_display_name=entry.journal.journaler_display_name,
                relation=entry.relation,
                retired=entry.journal.retired_at is not None,
            )
            for entry in journals
        ],
        default_surface=person.default_surface,
        removed_at=person.removed_at,
        role="steward" if person.is_steward else ("journaler" if written else "viewer"),
        journal_id=(
            written.journal.id if written else (journals[0].journal.id if journals else None)
        ),
        device_count=service.live_device_count(db, person.id),
        latest_link_state=link_state(links[0]) if links else None,
        **all_preferences(person),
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


def _email_job_out(db: Session, job: EmailJob) -> EmailJobOut:
    person = db.get(Person, job.person_id)
    return EmailJobOut(
        id=job.id,
        person_id=job.person_id,
        person_display_name=person.display_name if person is not None else "Someone",
        to=person.email if person is not None else None,
        kind=job.kind,
        status=job.status.value,
        attempts=job.attempts,
        due_at=job.due_at,
        sent_at=job.sent_at,
        error=job.error,
    )


# --- people ---------------------------------------------------------------------------


@router.get("/people")
def list_people(
    db: DbDep,
    include_removed: Annotated[bool, Query()] = False,
) -> list[AdminPersonOut]:
    """The family. Removed people only when asked for by name.

    Default-false so no existing caller starts seeing removed rows: the people list fetches once
    with `include_removed=true` and splits the result itself, which is one request rather than
    two and cannot show a person in both halves.
    """
    return [
        _admin_person_out(db, person)
        for person in service.list_people(db, include_removed=include_removed)
    ]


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


@router.post("/people/{person_id}/journal", status_code=status.HTTP_201_CREATED)
def give_person_journal(
    person_id: str, payload: GiveJournalIn, current: StewardDep, db: DbDep
) -> GivenJournalOut:
    """Give somebody who already exists a journal of their own.

    `POST /people/journaler` always makes a **new** `Person`, so there was no way to create a
    journal *for* somebody already here — a Steward who also writes, or the Viewer of
    `plans/complete/15 - multi-role-people/` who starts a journal after years of reading one.

    A claim link comes with it **only when nobody is signed in as this person anywhere**. For
    somebody who already has Evertold on their phone the link is a live credential with no job:
    their journal reaches them through the app they already hold, and sending the link instead
    mints a second device session on the same phone (see `api/auth.py::claim`).
    """
    person = service.get_person(db, person_id)
    service.give_journal(db, person_id=person.id, journal_title=payload.journal_title)
    issued = (
        None
        if service.has_live_device(db, person.id)
        else issue_link(db, person=person, purpose=LinkPurpose.claim, created_by=current.person)
    )
    logger.info(
        "Steward %s gave person %s a journal (link issued: %s)",
        current.person.id,
        person_id,
        issued is not None,
    )
    return GivenJournalOut(
        person=_admin_person_out(db, person),
        link=_issued_link_out(issued) if issued is not None else None,
    )


@router.get("/people/{person_id}/removal-impact")
def person_removal_impact(person_id: str, current: StewardDep, db: DbDep) -> RemovalImpactOut:
    """What removing this person would do. Read-only — changes nothing.

    Read by the admin person page on load so its warnings are on screen *before* the control is,
    per UX-PRINCIPLES §7: no modal confirmation, so the explanation has to arrive with the button.
    `blocked` comes from the same helper `remove_person` raises on, so the sentence the Steward
    reads and the 409 they would have got cannot disagree.
    """
    impact = service.removal_impact(db, person_id=person_id, actor_person_id=current.person.id)
    return RemovalImpactOut(**asdict(impact))


@router.delete("/people/{person_id}")
def remove_person(person_id: str, current: StewardDep, db: DbDep) -> AdminPersonOut:
    """Remove somebody from the family. Reversible, and deletes nothing.

    200 with the person rather than 204, following `revoke_person_journal`: the Steward's screen
    re-renders from this response, so a removal that races another tab leaves both showing the
    truth — and the response is the only place the caller learns `removed_at`.

    409s come from the service via `main.py::_ERROR_MAP`: `LastStewardError` for the last live
    helper, `SelfRemovalError` for the caller themself.
    """
    service.remove_person(db, person_id=person_id, actor_person_id=current.person.id)
    person = service.get_person(db, person_id)
    logger.info("Steward %s removed person %s from the family", current.person.id, person_id)
    return _admin_person_out(db, person)


@router.post("/people/{person_id}/restore")
def restore_person(person_id: str, current: StewardDep, db: DbDep) -> AdminPersonOut:
    """Put a removed person back. Idempotent on somebody who is not removed.

    A true undo: removal deleted nothing, so this returns their journals and their groups exactly
    as they were. Their devices stay signed out and a retired journal comes back with its cadence
    still `off` — both deliberate, see `people/service.py::restore_person`.
    """
    service.restore_person(db, person_id=person_id)
    person = service.get_person(db, person_id)
    logger.info("Steward %s restored person %s to the family", current.person.id, person_id)
    return _admin_person_out(db, person)


@router.get("/people/{person_id}/grants")
def list_person_grants(person_id: str, db: DbDep) -> list[PersonGrantOut]:
    """Which journals this person can read.

    Deliberately a route of its own rather than a field on `AdminPersonOut`: that schema's
    `role` is a single `Literal` and its `journal_id` is a single id, both of which are wrong
    for a person with more than one relationship. Reshaping them is `plans/multi-role-people/`
    phase 1's job, and doing it twice would be worse than doing it once.
    """
    return _person_grants(db, person_id)


@router.post("/people/{person_id}/grants", status_code=status.HTTP_201_CREATED)
def grant_person_journal(
    person_id: str, payload: GrantCreateIn, current: StewardDep, db: DbDep
) -> list[PersonGrantOut]:
    """Give somebody who already exists read access to one more journal.

    The whole point of the route: `POST /people/viewer` always creates a *new* Person, so a
    granddaughter reading both grandparents' journals needed two accounts, two links and two
    devices' worth of history.

    With no `audience_ids`, they join the journal's standing audience — the same default
    `routes/admin/+page.svelte::addViewer` applies, and without it a new grant would see
    nothing at all until somebody edited a group.

    201 and idempotent: `grant_viewer` tops up rather than duplicating, so a double-tapped
    button is a no-op, not a second grant. Returns the person's full grant list so the caller
    never has to follow up with a GET.
    """
    person = service.get_person(db, person_id)
    journal = service.get_journal(db, payload.journal_id)

    audience_ids = payload.audience_ids
    if audience_ids is None:
        audiences = service.list_audiences(db, journal.id)
        default = next(
            (a for a in audiences if a.id == journal.default_audience_id),
            audiences[0] if audiences else None,
        )
        audience_ids = [default.id] if default is not None else []

    service.grant_viewer(db, journal_id=journal.id, person_id=person.id, audience_ids=audience_ids)
    db.commit()
    logger.info(
        "Steward %s granted person %s access to journal %s",
        current.person.id,
        person_id,
        journal.id,
    )
    return _person_grants(db, person_id)


@router.delete("/people/{person_id}/grants/{journal_id}")
def revoke_person_journal(
    person_id: str, journal_id: str, current: StewardDep, db: DbDep
) -> list[PersonGrantOut]:
    """Take a grant back. Idempotent, and never touches a word anybody wrote.

    200 with the remaining grants rather than 204: the Steward's screen re-renders from this
    response, and a revoke that races another tab should leave both showing the truth.
    """
    service.revoke_viewer(db, journal_id=journal_id, person_id=person_id)
    logger.info(
        "Steward %s revoked person %s's access to journal %s",
        current.person.id,
        person_id,
        journal_id,
    )
    return _person_grants(db, person_id)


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
    issued = issue_link(db, person=person, purpose=purpose, created_by=current.person)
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


# --- email ------------------------------------------------------------------------------


@router.get("/email/jobs")
def list_email_jobs(
    db: DbDep, status_filter: str | None = None, limit: int = 100
) -> list[EmailJobOut]:
    """Recent outbound mail, newest first. `status_filter=dead` is the dead-letter view."""
    if status_filter == "dead":
        jobs = mail_queue.dead_letters(db, limit=limit)
    else:
        jobs = mail_queue.recent(db, limit=limit)
    return [_email_job_out(db, job) for job in jobs]


@router.post("/email/jobs/{job_id}/retry")
def retry_email_job(job_id: str, current: StewardDep, db: DbDep) -> EmailJobOut:
    """Put a dead letter back in the queue with a clean slate. 404 if it is not dead —
    reviving a pending job would only reset its backoff."""
    job = mail_queue.revive(db, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="That job isn't a dead letter.")
    logger.info("Steward %s revived dead email job %s", current.person.id, job_id)
    return _email_job_out(db, job)


@router.get("/email/status")
def email_status(db: DbDep) -> EmailStatusOut:
    """Is email configured at all, and how is the queue doing?"""
    settings = get_settings()
    since = utcnow() - timedelta(days=7)
    pending = db.query(EmailJob).filter(EmailJob.status == EmailJobStatus.pending).count()
    dead = db.query(EmailJob).filter(EmailJob.status == EmailJobStatus.dead).count()
    sent_last_7_days = (
        db.query(EmailJob)
        .filter(EmailJob.status == EmailJobStatus.sent, EmailJob.sent_at >= since)
        .count()
    )
    return EmailStatusOut(
        configured=get_transport(settings) is not None,
        dev_mailbox=settings.dev_mailbox,
        pending=pending,
        dead=dead,
        sent_last_7_days=sent_last_7_days,
    )


@router.get("/backups/status")
def backup_status() -> BackupStatusOut:
    """How the two backup layers are doing, per the sidecars' status files.

    No database access at all — this reads files on the data volume, which is exactly what
    makes it still answerable when the database is the thing that is broken.
    """
    statuses = backup_status_service.read_all()
    return BackupStatusOut(
        targets=[
            BackupTargetOut(
                target=s.target,
                staleness=str(s.staleness),
                ok=s.ok,
                finished_at=s.finished_at,
                age_seconds=s.age_seconds,
                threshold_seconds=s.threshold_seconds,
                repository=s.repository,
                error=s.error,
            )
            for s in statuses
        ],
        overall=str(backup_status_service.overall(statuses)),
    )


@router.get("/attachments/integrity")
def attachment_integrity(
    db: DbDep, deep: Annotated[bool, Query()] = False
) -> AttachmentIntegrityOut:
    """Whether every attachment row still has its file.

    Lives beside `GET /admin/backups/status` on purpose: this is the question that status
    cannot answer. Litestream's replica being fresh says the database is safe and says nothing
    at all about the photographs, because Litestream replicates the database file and nothing
    else (docs/ops/BACKUPS.md §1). A non-zero `missing_count` after a restore means the restore
    was database-only and the files need to come from the restic snapshot.

    `deep=1` re-hashes every stored file. It is O(bytes) — a Steward action and a restore-drill
    step, never something a page polls.
    """
    result = attachment_integrity_service.report(db, deep=deep)
    logger.info(
        "Attachment integrity report: %d attachment(s), %d missing, %d orphaned, deep=%s",
        result.attachment_count,
        result.missing_count,
        result.orphan_count,
        deep,
    )
    return AttachmentIntegrityOut(
        attachment_count=result.attachment_count,
        referenced_digest_count=result.referenced_digest_count,
        stored_blob_count=result.stored_blob_count,
        missing_count=result.missing_count,
        missing_attachment_ids=result.missing_attachment_ids,
        orphan_count=result.orphan_count,
        orphan_digests=result.orphan_digests,
        corrupt_digests=result.corrupt_digests,
        deep=result.deep,
        ok=result.ok,
    )


@router.patch("/people/{person_id}/contact")
def patch_person_contact(
    person_id: str, payload: AdminContactPatch, current: StewardDep, db: DbDep
) -> AdminPersonOut:
    """The Steward's version of `PATCH /api/auth/me`, set-only, same semantics.

    An elder never opens a settings screen to type their own address (UX-PRINCIPLES §15 and
    the whole claim-link design), so this is the only path by which a Journaler gets one.
    """
    person = service.get_person(db, person_id)
    changed = False
    if "email" in payload.model_fields_set:
        person.email = payload.email
        changed = True
    for kind, column in TOGGLE_BY_KIND.items():
        if kind in payload.model_fields_set:
            setattr(person, column, getattr(payload, kind))
            changed = True
    if changed:
        db.commit()
        logger.info(
            "Steward %s updated contact details for person %s", current.person.id, person_id
        )
    return _admin_person_out(db, person)


@router.patch("/people/{person_id}/surface")
def patch_person_surface(
    person_id: str, payload: SurfaceUpdate, current: StewardDep, db: DbDep
) -> AdminPersonOut:
    """Which app this person opens first, when they hold more than one role.

    Steward-only like the rest of this router: an elder never opens a settings screen
    (UX-PRINCIPLES §15), and this is the one setting that decides what they see when they tap
    the icon on their home screen.

    Not folded into `PATCH /people/{id}/contact`: that route is set-only over
    `model_fields_set` so that omitting a field leaves it alone, and `default_surface`'s
    `null` is a *meaningful* value ("clear it"), which that idiom cannot express.
    """
    person = service.set_default_surface(db, person_id=person_id, surface=payload.default_surface)
    logger.info(
        "Steward %s set person %s's landing surface to %s",
        current.person.id,
        person_id,
        payload.default_surface or "auto",
    )
    return _admin_person_out(db, person)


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


@router.patch("/devices/{device_session_id}")
def rename_device(
    device_session_id: str, payload: DevicePatch, current: StewardDep, db: DbDep
) -> DeviceOut:
    """Override the UA-derived label, e.g. to tell two same-model iPhones apart."""
    device = service.rename_device(db, device_session_id=device_session_id, label=payload.label)
    logger.info("Steward %s renamed device %s", current.person.id, device_session_id)
    return DeviceOut(
        id=device.id,
        label=device.label,
        created_at=device.created_at,
        last_seen_at=device.last_seen_at,
        revoked_at=device.revoked_at,
        is_current=device.id == current.session.id,
    )


@router.delete("/devices/{device_session_id}")
def revoke_device(device_session_id: str, current: StewardDep, db: DbDep) -> DeviceOut:
    """Revoke a device. Idempotent.

    A Steward killing a lost laptop from a second device is the normal case, so this does
    perform the revocation even when the target is the caller's own session — but the
    response flags `is_current` so the UI can warn about signing itself out.
    """
    device = service.get_device(db, device_session_id)
    is_current = device.id == current.session.id
    revoke_session(db, device, reason=RevokeReason.steward)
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
    # Deliberately unbounded: groups a Steward creates by hand, bounded by family size.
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


@router.delete("/audiences/{audience_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_audience(audience_id: str, db: DbDep) -> Response:
    service.delete_audience(db, audience_id=audience_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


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
def list_journal_prompts(
    journal_id: str,
    db: DbDep,
    limit: Annotated[int, Query(ge=1, le=paging.MAX_PAGE_SIZE)] = paging.DEFAULT_PAGE_SIZE,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> PromptPageOut:
    """The full pile in every state — offered, answered, skipped and snoozed included.

    Deliberately not `list_pile`: that one answers "what is this elder still waiting to be
    asked", which is the Journaler's question, not the Steward's. One bounded page; see
    `prompts/service.py::list_all_prompts` for why this list needs paging at all.
    """
    service.get_journal(db, journal_id)
    page = prompts_service.list_all_prompts(db, journal_id, limit=limit, offset=offset)
    return PromptPageOut.from_page(page)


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
    # Deliberately unbounded: a journal's cast of named people, bounded by family size.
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
