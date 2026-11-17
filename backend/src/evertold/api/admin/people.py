"""Steward administration of people: the family list, creation, removal, grants, contact.

Also owns `admin_person_out`, the one serializer every route that returns a person shares.
"""

import logging
from dataclasses import asdict
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from evertold.api.admin.links import issued_link_out
from evertold.api.schemas import (
    AdminContactPatch,
    AdminPersonOut,
    GiveJournalIn,
    GivenJournalOut,
    GrantCreateIn,
    NewJournalerIn,
    NewPersonOut,
    NewViewerIn,
    PersonGrantOut,
    PersonJournalOut,
    RemovalImpactOut,
    SurfaceUpdate,
)
from evertold.auth.deps import StewardDep
from evertold.auth.links import issue_link, link_state, links_for
from evertold.db import get_session
from evertold.journals.service import ConflictStateError
from evertold.mail.prefs import TOGGLE_BY_KIND, all_preferences
from evertold.models import Journal, LinkPurpose, Person
from evertold.people import service

logger = logging.getLogger(__name__)

router = APIRouter()

DbDep = Annotated[Session, Depends(get_session)]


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


def admin_person_out(db: Session, person: Person) -> AdminPersonOut:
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


# --- people -------------------------------------------------------------------------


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
        admin_person_out(db, person)
        for person in service.list_people(db, include_removed=include_removed)
    ]


@router.post("/people/journaler", status_code=status.HTTP_201_CREATED)
def create_journaler(payload: NewJournalerIn, current: StewardDep, db: DbDep) -> NewPersonOut:
    person, _journal = service.create_journaler(
        db, display_name=payload.display_name, email=payload.email
    )
    issued = issue_link(db, person=person, purpose=LinkPurpose.claim, created_by=current.person)
    return NewPersonOut(person=admin_person_out(db, person), link=issued_link_out(issued))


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
    return NewPersonOut(person=admin_person_out(db, person), link=issued_link_out(issued))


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
        person=admin_person_out(db, person),
        link=issued_link_out(issued) if issued is not None else None,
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
    return admin_person_out(db, person)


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
    return admin_person_out(db, person)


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


@router.patch("/people/{person_id}/contact")
def patch_person_contact(
    person_id: str, payload: AdminContactPatch, current: StewardDep, db: DbDep
) -> AdminPersonOut:
    """The Steward's version of `PATCH /api/auth/me`, set-only, same semantics.

    An elder never opens a settings screen to type their own address (UX-PRINCIPLES §15 and
    the whole claim-link design), so this is the only path by which a Journaler gets one.

    A *Steward's* email is refused here (409), the caller's own row included: `/forgot` mails
    the reset link to it, so it changes only through `PATCH /api/auth/me` with their password
    (BACKLOG #34b). Re-sending the unchanged address and the mail toggles still work.
    """
    person = service.get_person(db, person_id)
    if "email" in payload.model_fields_set and person.is_steward and payload.email != person.email:
        raise ConflictStateError(
            "A Steward changes their own email, from their Settings, with their password."
        )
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
    return admin_person_out(db, person)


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
    return admin_person_out(db, person)
