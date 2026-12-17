"""People service: creating accounts, listing devices, and managing audiences.

Nothing here knows about HTTP — it raises domain exceptions the API layer maps to status
codes, exactly as `journals/service.py` does, so a future CLI or import path can reuse it.

The rule that shows up in nearly every function: **an audience only ever belongs to one
journal, and the schema cannot enforce it.** `journal.default_audience_id` is deliberately
FK-less, and `audience.journal_id` is a plain FK that says nothing about which journal a
caller meant. Every lookup here re-asserts ownership, the same way `journals/visibility.py`
does — two cross-journal leaks were already found that way.
"""

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

import sqlalchemy as sa
from sqlalchemy.orm import Session

from evertold.auth.links import invalidate_unused_links
from evertold.auth.passwords import hash_password
from evertold.auth.sessions import revoke_session
from evertold.models import (
    Audience,
    AudienceMember,
    Cadence,
    DeviceSession,
    Entry,
    EntryShare,
    Grant,
    GrantRole,
    Journal,
    Person,
    RevokeReason,
)
from evertold.models.base import utcnow
from evertold.sync.reach import (
    audience_member_person_ids,
    audience_reaches_entries,
    mark_reach_changed,
)

logger = logging.getLogger(__name__)

_STARTER_AUDIENCE_NAME = "Family"


def steward_exists(session: Session) -> bool:
    """True once the first Steward has been created (first-run setup is done)."""
    found = session.execute(
        sa.select(Person.id).where(Person.is_steward.is_(True)).limit(1)
    ).first()
    return found is not None


class PersonNotFoundError(Exception):
    """No such person, or no such journal/audience/device."""


class InvalidAudienceError(Exception):
    """An audience that does not belong to the journal in question."""


class LastStewardError(Exception):
    """Refusing to remove the only Steward — that would lock the family out permanently."""


class SelfGrantError(Exception):
    """Refusing to grant somebody read access to the journal they write."""


class DefaultAudienceInUseError(Exception):
    """Refusing to delete a journal's standing default audience."""


class AlreadyWritesError(Exception):
    """Refusing to give somebody a second journal of their own."""


class DeviceRevokedError(Exception):
    """Refusing to rename a device that has already been signed out."""


class SelfRemovalError(Exception):
    """Refusing to remove the Steward making the request — it would sign them out mid-action."""


#: What the help footer says when a family has no Steward at all — unreachable in practice
#: (bootstrap makes one), but every screen and every email still needs something kind to print.
NO_STEWARD_NAME = "the person who set this up"

#: The three apps a person can land in. Values are the wire contract for
#: `AdminPersonOut.default_surface` and `PersonOut.default_surface`; `landingRouteFor` in the
#: SPA maps them to routes, so this list and that map are the two halves of one decision.
SURFACES: tuple[str, ...] = ("admin", "journal", "feed")


class UnknownSurfaceError(Exception):
    """A landing surface that is not one of `SURFACES`."""


@dataclass(frozen=True)
class PersonJournal:
    """One journal a person has a relationship with, and which relationship it is."""

    journal: Journal
    relation: Literal["writes", "reads"]


@dataclass(frozen=True)
class RemovalImpact:
    """What removing this person would actually do, for the Steward to read before they tap.

    Computed, never stored. `blocked` is the reason removal would be refused, or None — the
    admin screen reads it to disable the control *and* explain why, rather than offering a
    button whose only outcome is a 409.
    """

    person_id: str
    display_name: str
    #: The journal they write, which removal would retire. None for somebody who only reads.
    writes_journal_id: str | None
    writes_journal_title: str | None
    #: Memories in that journal that are not in the trash. The number the warning quotes.
    entry_count: int
    #: How many *other* people would lose sight of that journal when it retires.
    reader_count: int
    #: How many journals this person would stop being able to read.
    reads_count: int
    #: Live device sessions that would be signed out.
    device_count: int
    blocked: Literal["last_steward", "self"] | None


def help_contact(session: Session) -> tuple[str, str | None]:
    """The name and number the "Need help?" footer shows (UX-PRINCIPLES §14).

    The **oldest** Steward by `created_at`, so the footer names the same person from one
    screen to the next and from one email to the next — a footer that changes whenever a
    second Steward is added reads as the app being unsure who to ask.

    One helper for both surfaces: the API's `/auth/help-contact` and the claim page read it,
    and `mail/context.py` puts it in every email footer.

    Removed Stewards are skipped: `remove_person` keeps `is_steward` True so Restore is a true
    undo, so the footer would otherwise print the name and number of somebody who can no longer
    answer. A family with no live Steward falls back to `NO_STEWARD_NAME`, which is what that
    constant is for.
    """
    steward = (
        session.execute(
            sa.select(Person)
            .where(Person.is_steward.is_(True), Person.removed_at.is_(None))
            .order_by(Person.created_at.asc())
            .limit(1)
        )
        .scalars()
        .first()
    )
    if steward is None:
        return (NO_STEWARD_NAME, None)
    return (steward.display_name, steward.phone)


def get_person(session: Session, person_id: str) -> Person:
    person = session.get(Person, person_id)
    if person is None:
        raise PersonNotFoundError("We couldn't find that person.")
    return person


def get_journal(session: Session, journal_id: str) -> Journal:
    journal = session.get(Journal, journal_id)
    if journal is None:
        raise PersonNotFoundError("We couldn't find that journal.")
    return journal


def get_audience(session: Session, audience_id: str) -> Audience:
    audience = session.get(Audience, audience_id)
    if audience is None:
        raise PersonNotFoundError("We couldn't find that group.")
    return audience


def create_journal_with_starter_audience(
    session: Session,
    *,
    journaler_person_id: str,
    display_name: str,
    journal_title: str | None,
) -> Journal:
    """Shared by `create_journaler`, `create_steward_with_journal`, and `give_journal`: a
    journal plus its starter audience, set as the journal's default so it is never in the
    "standing entries visible to nobody" state a null default produces — see
    `journals/visibility.py::visible_entry_filter`, whose `in_default_audience` join simply
    stops matching."""
    journal = Journal(
        journaler_person_id=journaler_person_id,
        title=journal_title or f"{display_name}'s journal",
    )
    session.add(journal)
    session.flush()

    audience = Audience(journal_id=journal.id, name=_STARTER_AUDIENCE_NAME)
    session.add(audience)
    session.flush()
    journal.default_audience_id = audience.id
    return journal


def create_journaler(
    session: Session,
    *,
    display_name: str,
    email: str | None = None,
    journal_title: str | None = None,
) -> tuple[Person, Journal]:
    """Create a Journaler, their journal, and a starter audience, in one transaction."""
    person = Person(display_name=display_name, email=email)
    session.add(person)
    session.flush()

    journal = create_journal_with_starter_audience(
        session,
        journaler_person_id=person.id,
        display_name=display_name,
        journal_title=journal_title,
    )

    session.commit()
    logger.info("Created journaler %s with journal %s", person.id, journal.id)
    return person, journal


def _steward_person(*, display_name: str, password: str) -> Person:
    return Person(
        display_name=display_name,
        is_steward=True,
        password_hash=hash_password(password),
    )


def create_steward(session: Session, *, display_name: str, password: str) -> Person:
    """Create an additional bare Steward, with no journal.

    Dev/test-only, called from the `EVERTOLD_DEV_SEED_API`-gated `/dev/steward` route — the
    twin of `create_steward_with_journal` without the journal, so the e2e suite can exercise
    `give_journal`'s admin-UI path (the "give a Steward their own journal" flow) against a
    Steward nothing else in the suite touches.
    """
    person = _steward_person(display_name=display_name, password=password)
    session.add(person)
    session.commit()
    logger.info("Created steward %s with no journal", person.id)
    return person


def create_steward_with_journal(
    session: Session,
    *,
    display_name: str,
    password: str,
    journal_title: str | None = None,
) -> tuple[Person, Journal]:
    """Create an additional Steward who also writes their own journal.

    Dev/test-only, called from the `EVERTOLD_DEV_SEED_API`-gated `/dev/steward-with-journal`
    route. The public bootstrap flow (`api/auth.py::bootstrap`) permits exactly one Steward,
    but the domain already tolerates more than one (`help_contact` picks the oldest by
    `created_at`; `LastStewardError` guards only against removing the *last* one) — this
    exists so the e2e suite can exercise "a Steward who writes" without mutating the shared
    bootstrapped Steward every other spec assumes owns no journal.
    """
    person = _steward_person(display_name=display_name, password=password)
    session.add(person)
    session.flush()

    journal = create_journal_with_starter_audience(
        session,
        journaler_person_id=person.id,
        display_name=display_name,
        journal_title=journal_title,
    )

    session.commit()
    logger.info("Created steward-with-journal %s with journal %s", person.id, journal.id)
    return person, journal


def give_journal(session: Session, *, person_id: str, journal_title: str | None = None) -> Journal:
    """The admin action: a journal for somebody who already exists. Commits.

    Refuses a second journal (`AlreadyWritesError`). One person writing two journals is
    `docs/FUTURE-IDEAS.md` item 13 (multi-journaler collaboration) and nothing downstream is built
    for it: `list_journals` would return two, `ownJournal.ts` picks one, and
    `CachedAuth.journal_id` is a single id.
    """
    person = get_person(session, person_id)
    existing = session.execute(
        sa.select(Journal.id).where(Journal.journaler_person_id == person.id)
    ).scalar_one_or_none()
    if existing is not None:
        raise AlreadyWritesError(f"{person.display_name} already has a journal.")

    journal = create_journal_with_starter_audience(
        session,
        journaler_person_id=person.id,
        display_name=person.display_name,
        journal_title=journal_title,
    )
    if person.default_surface is None:
        # Landing surface, chosen once at promotion so the family can *see* it in the admin
        # picker rather than inheriting an invisible cascade.
        #
        # For a Steward it is load-bearing: without it `landingRouteFor`'s Steward-first
        # cascade (frontend/src/lib/session.ts) sends them straight back to /admin the moment
        # they claim this journal's link — greeted as a writer, landed as an administrator.
        # For everybody else the cascade already answers "/home", so this changes no
        # destination; it changes the surface picker from "Work it out for them" to "Their own
        # journal", which is a choice a family can then change.
        #
        # Only when nothing was already chosen: somebody who picked a surface before writing
        # anywhere keeps that choice.
        person.default_surface = "journal"
    session.commit()
    logger.info("Gave person %s a journal of their own: %s", person_id, journal.id)
    return journal


def create_viewer(
    session: Session,
    *,
    display_name: str,
    journal_id: str,
    audience_ids: Sequence[str],
    email: str | None = None,
) -> Person:
    """Create a Viewer, grant them read access to the journal, and add them to audiences."""
    journal = get_journal(session, journal_id)
    _require_audiences_of(session, journal_id=journal.id, audience_ids=audience_ids)

    person = Person(display_name=display_name, email=email)
    session.add(person)
    session.flush()

    grant_viewer(session, journal_id=journal.id, person_id=person.id, audience_ids=audience_ids)
    session.commit()
    logger.info("Created viewer %s on journal %s", person.id, journal.id)
    return person


def grant_viewer(
    session: Session,
    *,
    journal_id: str,
    person_id: str,
    audience_ids: Sequence[str],
) -> None:
    """Idempotently give someone viewer access plus audience membership.

    Shared by `create_viewer` and the claim path, where an invite's `grant_payload` is
    re-applied as a top-up in case the grant was cleaned up between issue and redemption.
    """
    _require_audiences_of(session, journal_id=journal_id, audience_ids=audience_ids)

    journal = get_journal(session, journal_id)
    if journal.journaler_person_id == person_id:
        # Not merely redundant — `visible_entry_filter`'s `is_journaler` branch already
        # covers the writer. It is actively wrong: `journals/service.py::list_journal_readers`
        # selects grants with `role == viewer`, so a self-grant would offer the Journaler
        # themself as a share target in their own visibility picker.
        logger.warning("Rejected a viewer grant naming journal %s's own writer", journal_id)
        raise SelfGrantError("They already write this journal.")

    existing_grant = session.get(Grant, {"journal_id": journal_id, "person_id": person_id})
    if existing_grant is None:
        session.add(Grant(journal_id=journal_id, person_id=person_id, role=GrantRole.viewer))

    added_audiences: list[Audience] = []
    for audience_id in audience_ids:
        member = session.get(AudienceMember, {"audience_id": audience_id, "person_id": person_id})
        if member is None:
            session.add(AudienceMember(audience_id=audience_id, person_id=person_id))
            added_audiences.append(get_audience(session, audience_id))
    # A new grant always marks (a direct `EntryShare` naming them may now resolve); a claim-path
    # top-up that creates nothing marks nobody.
    if existing_grant is None or any(audience_reaches_entries(session, a) for a in added_audiences):
        mark_reach_changed(session, [person_id])
    session.flush()


def list_grants(session: Session, person_id: str) -> Sequence[Grant]:
    """Every journal this person has been granted read access to, oldest journal first.

    Ordered by the *journal's* `created_at` rather than by grant, so the Steward's list and
    the Viewer's own header switcher (`journals/service.py::list_journals`, ordered the same
    way) name the journals in the same order. A person reading two journals should not have
    to re-find the switcher's second entry in a different place on the admin screen.
    """
    get_person(session, person_id)
    return (
        session.execute(
            sa.select(Grant)
            .join(Journal, Journal.id == Grant.journal_id)
            .where(Grant.person_id == person_id)
            .order_by(Journal.created_at.asc())
        )
        .scalars()
        .all()
    )


def revoke_viewer(session: Session, *, journal_id: str, person_id: str) -> None:
    """Take a grant back. Idempotent — revoking what is not granted is a no-op, not an error.

    An accepted exception to the no-hard-deletes invariant, on the same grounds as
    `delete_audience`: a grant is an access label, not a memory.

    Two rows go and one stays, deliberately:

    * The `Grant` goes. It is the switch — `journals/visibility.py::visible_entry_filter`
      gates its whole viewer branch on `has_grant`, so this alone ends every read, on every
      path (list, get, search, sync, export), with nothing else to remember.
    * The person's `AudienceMember` rows **for this journal's audiences** go with it. Not for
      visibility (the grant already did that) but for honesty: `set_audience_members` refuses
      an ungranted person (`_require_grants_on`), so a lingering membership would put somebody
      in a roster the Steward cannot then edit.
    * `EntryShare` rows naming this person **stay**. Those are the *Journaler's* explicit
      per-entry decisions about who may read one story. They are inert without a grant, and
      deleting them would silently discard a choice an elder made — and one that a later
      re-grant is expected to restore.

    No `mark_reach_changed`: the journal leaves the person's `pull` `journal_ids` and their
    client prunes its rows (re-stamping could not reach them, see `sync/reach.py`).
    """
    get_journal(session, journal_id)
    get_person(session, person_id)

    grant = session.get(Grant, {"journal_id": journal_id, "person_id": person_id})
    if grant is None:
        return

    audience_ids = sa.select(Audience.id).where(Audience.journal_id == journal_id)
    session.execute(
        sa.delete(AudienceMember).where(
            AudienceMember.person_id == person_id,
            AudienceMember.audience_id.in_(audience_ids),
        )
    )
    session.delete(grant)
    session.commit()
    logger.info("Revoked person %s's grant on journal %s", person_id, journal_id)


def remove_person(session: Session, *, person_id: str, actor_person_id: str) -> Person:
    """Remove somebody from the family. Reversible by `restore_person`. Commits.

    **Deletes nothing.** Not one row. `Grant`, `AudienceMember` and `EntryShare` rows all stay
    exactly where they are, for the reason `revoke_viewer` already gives for shares: they are
    somebody's recorded decision, they are inert once nothing can authenticate as this person,
    and throwing them away would make Restore a re-setup rather than an undo. Entries the
    person wrote are untouched — memories are sacred, and that is the whole point of retiring
    the journal instead of deleting it.

    What it does do, in order:

    * Stamps `person.removed_at`. This is the switch. `auth/deps.py::resolve_current_person`
      refuses a removed person, so every authenticated route stops for them at once, and
      `mail/prefs.py::may_send` refuses them, so every kind of email stops too.
    * Revokes every live `DeviceSession`. Belt-and-braces on top of the auth check — a
      lingering live row would be a lie in the Steward's device list.
    * Burns every unused claim and invite link, so a link already texted to the wrong person
      cannot mint a session that `resolve_current_person` would then have to catch.
    * If they write a journal: stamps `journal.retired_at` and forces `cadence = Cadence.off`.
      Retirement drops the journal out of `journals/service.py::list_journals`, which prunes it
      from every Viewer's mirror and feed; cadence-off stops the scheduler queueing questions
      at a journal nobody can answer. `visible_entry_filter` is deliberately NOT consulted or
      changed — see `models/journal.py::Journal.retired_at`.

    Idempotent: removing an already-removed person leaves `removed_at` where it is (a second
    stamp would misreport when access actually ended) and re-runs the rest harmlessly.

    Refuses two cases, both via `_removal_block` so the screen's warning and this 409 agree:
    the caller themself (`SelfRemovalError`) and the last live Steward (`LastStewardError`).
    """
    person = get_person(session, person_id)
    block = _removal_block(session, person=person, actor_person_id=actor_person_id)
    if block == "self":
        raise SelfRemovalError("You can't remove yourself.")
    if block == "last_steward":
        raise LastStewardError("There has to be at least one helper.")

    if person.removed_at is None:
        person.removed_at = utcnow()

    for device in list_devices(session, person_id):
        # revoke_session commits per call and is idempotent; re-revoking does not move
        # `revoked_at`.
        revoke_session(session, device, reason=RevokeReason.person_removed)

    invalidate_unused_links(session, person_id=person_id)

    written = (
        session.execute(sa.select(Journal).where(Journal.journaler_person_id == person_id))
        .scalars()
        .first()
    )
    if written is not None:
        if written.retired_at is None:
            written.retired_at = utcnow()
        written.cadence = Cadence.off

    session.commit()
    logger.info(
        "Removed person %s from the family%s",
        person_id,
        f" and retired journal {written.id}" if written is not None else "",
    )
    return person


def restore_person(session: Session, *, person_id: str) -> Person:
    """Put a removed person back. Commits. A no-op on somebody who is not removed.

    A true undo, because removal deleted nothing: clearing `removed_at` restores every grant
    and every group membership exactly as they were, and un-retiring their journal puts it back
    in every Viewer's switcher and feed on the next boot.

    Two things deliberately do NOT come back:

    * **Sessions.** Every device has to claim a fresh link. Restoring a revoked session would
      re-arm a cookie on a phone that may be the reason the person was removed.
    * **Cadence.** The journal comes back with `cadence` still `off`, so a Steward chooses a
      schedule deliberately rather than an elder being surprised by a question on a journal
      that was retired last month.
    """
    person = get_person(session, person_id)
    if person.removed_at is None:
        return person
    person.removed_at = None
    # While removed, `set_audience_members` skipped them, so their mirror can be behind in ways
    # no other mark caught.
    mark_reach_changed(session, [person_id])

    written = (
        session.execute(sa.select(Journal).where(Journal.journaler_person_id == person_id))
        .scalars()
        .first()
    )
    if written is not None:
        written.retired_at = None

    session.commit()
    logger.info("Restored person %s to the family", person_id)
    return person


def _require_audiences_of(
    session: Session, *, journal_id: str, audience_ids: Sequence[str]
) -> Sequence[Audience]:
    """Load audiences, insisting every one of them belongs to `journal_id`.

    A foreign audience id would quietly expose one family's memories to another journal's
    members — the schema cannot catch it, so this is the only guard.
    """
    if not audience_ids:
        return []
    audiences = (
        session.execute(sa.select(Audience).where(Audience.id.in_(list(audience_ids))))
        .scalars()
        .all()
    )
    found = {audience.id for audience in audiences}
    missing = [audience_id for audience_id in audience_ids if audience_id not in found]
    foreign = [audience.id for audience in audiences if audience.journal_id != journal_id]
    if missing or foreign:
        logger.warning("Rejected audiences not belonging to journal %s", journal_id)
        raise InvalidAudienceError("That group doesn't belong to this journal.")
    return audiences


def list_people(session: Session, *, include_removed: bool = False) -> Sequence[Person]:
    """Everyone in the family, oldest first. Removed people are excluded by default.

    `include_removed` is what the admin people list's "Removed" disclosure reads, so the Steward
    has one function and one ordering for both halves of that screen rather than a second query
    that could drift out of step with this one. Every other caller wants the default: a removed
    person must not appear in a picker, a roster, or a count.

    Deliberately unbounded: this list is one household's members. It is bounded by how many
    people a family invites, not by how long they use the app — the growth-over-time lists
    (entries, prompts, asks, notifications) are the ones that page.
    """
    query = sa.select(Person).order_by(Person.created_at.asc())
    if not include_removed:
        query = query.where(Person.removed_at.is_(None))
    return session.execute(query).scalars().all()


def person_journals(session: Session, person_id: str) -> list[PersonJournal]:
    """Every journal this person writes or may read, oldest journal first.

    The same "writes or is granted" set `journals/service.py::list_journals` returns to the
    person themself, in the same order — so the Steward's admin screen names a family's
    journals in the order that person's own header switcher does. Two lists of the same thing
    in two different orders is how a helper on the phone and an elder on the iPad end up
    describing different journals with the same words.

    A person can appear in both legs only through a self-grant, which `grant_viewer` refuses
    (`SelfGrantError`); `writes` wins here regardless, so a legacy row cannot produce a
    duplicate.
    """
    has_grant = (
        sa.select(Grant.journal_id)
        .where(Grant.journal_id == Journal.id, Grant.person_id == person_id)
        .exists()
    )
    journals = (
        session.execute(
            sa.select(Journal)
            .where(sa.or_(Journal.journaler_person_id == person_id, has_grant))
            .order_by(Journal.created_at.asc())
        )
        .scalars()
        .all()
    )
    return [
        PersonJournal(
            journal=journal,
            relation="writes" if journal.journaler_person_id == person_id else "reads",
        )
        for journal in journals
    ]


def person_roles(person: Person, journals: Sequence[PersonJournal]) -> list[str]:
    """Every role this person holds, most-defining first.

    Order is `journaler`, `viewer`, `steward` — the same order `admin/people.ts::ROLE_ORDER`
    sorts the people list by, and for the same reason: the family is here because somebody
    writes. It is deliberately NOT a cascade. `_person_role`, which this replaces, returned
    "steward" before it looked at anything else, which is why a Steward who also writes was
    invisible as a writer on every screen.

    Takes the already-computed journals rather than a session, so a caller rendering a list of
    people runs one query per person, not two.
    """
    roles = []
    if any(entry.relation == "writes" for entry in journals):
        roles.append("journaler")
    if any(entry.relation == "reads" for entry in journals):
        roles.append("viewer")
    if person.is_steward:
        roles.append("steward")
    return roles


def removal_impact(session: Session, *, person_id: str, actor_person_id: str) -> RemovalImpact:
    """Everything the Steward's warning needs, in one call. Read-only — commits nothing.

    `actor_person_id` is the Steward making the request, so `blocked` can name self-removal
    before the button is ever offered. Kept a separate read rather than folded into
    `AdminPersonOut`: the people *list* renders one row per person and must not run four extra
    counting queries per row for a control only the person's own page shows.
    """
    person = get_person(session, person_id)
    journals = person_journals(session, person_id)
    written = next((entry for entry in journals if entry.relation == "writes"), None)

    entry_count = 0
    reader_count = 0
    if written is not None:
        entry_count = session.execute(
            sa.select(sa.func.count(Entry.id)).where(
                Entry.journal_id == written.journal.id, Entry.deleted_at.is_(None)
            )
        ).scalar_one()
        reader_count = session.execute(
            sa.select(sa.func.count(Grant.person_id)).where(
                Grant.journal_id == written.journal.id, Grant.role == GrantRole.viewer
            )
        ).scalar_one()

    return RemovalImpact(
        person_id=person.id,
        display_name=person.display_name,
        writes_journal_id=written.journal.id if written else None,
        writes_journal_title=written.journal.title if written else None,
        entry_count=entry_count,
        reader_count=reader_count,
        reads_count=sum(1 for entry in journals if entry.relation == "reads"),
        device_count=live_device_count(session, person_id),
        blocked=_removal_block(session, person=person, actor_person_id=actor_person_id),
    )


def _removal_block(
    session: Session, *, person: Person, actor_person_id: str
) -> Literal["last_steward", "self"] | None:
    """Why removal would be refused, or None. The single source both `removal_impact` and
    `remove_person` read, so the screen's explanation and the route's 409 can never disagree."""
    if person.id == actor_person_id:
        return "self"
    if person.is_steward and _live_steward_count(session, excluding_person_id=person.id) == 0:
        return "last_steward"
    return None


def _live_steward_count(session: Session, *, excluding_person_id: str) -> int:
    """Stewards who are not removed, ignoring one person.

    `removed_at`, not just `is_steward`: a removed Steward keeps `is_steward` True so
    `restore_person` is a true undo, which means counting rows alone would happily leave a
    family with a Steward who cannot sign in — locked out permanently, which is the exact
    thing `LastStewardError` exists to prevent.
    """
    return session.execute(
        sa.select(sa.func.count(Person.id)).where(
            Person.is_steward.is_(True),
            Person.removed_at.is_(None),
            Person.id != excluding_person_id,
        )
    ).scalar_one()


def set_default_surface(session: Session, *, person_id: str, surface: str | None) -> Person:
    """Record which app this person opens first. `None` clears it back to "work it out".

    Only checks that the name is a known surface — deliberately *not* that this person can
    currently reach it. Access changes (a grant revoked, a journal not yet created) and a
    stored surface has to degrade at read time, in `landingRouteFor`, or a family would have
    to remember to come back here and fix a setting they cannot see is now wrong.
    """
    person = get_person(session, person_id)
    if surface is not None and surface not in SURFACES:
        raise UnknownSurfaceError("We don't know that screen.")
    person.default_surface = surface
    session.commit()
    logger.info("Person %s now opens %s first", person_id, surface or "whatever fits")
    return person


def live_device_count(session: Session, person_id: str) -> int:
    """How many devices this person can open Evertold on right now.

    "Live" is `revoked_at IS NULL` and nothing else — deliberately **not** also
    `sessions.py::is_expired`. An elder's session window is long and `last_seen_at` moves on
    every request, so a session that has merely gone quiet is still the phone in their hand;
    counting it as gone would hand the Steward a one-time link nobody needs.

    The single source for every "how many devices" answer: `has_live_device`,
    `removal_impact`'s `device_count`, and `api/admin/people.py::admin_person_out`'s. They used to
    be three expressions and the third counted revoked rows too, which is `BACKLOG.md` item 8
    on the people list — a Steward with one phone reading "7 devices".
    """
    return session.execute(
        sa.select(sa.func.count(DeviceSession.id)).where(
            DeviceSession.person_id == person_id,
            DeviceSession.revoked_at.is_(None),
        )
    ).scalar_one()


def has_live_device(session: Session, person_id: str) -> bool:
    """Whether this person can already open Evertold on a device of their own.

    See `live_device_count` for what "live" means and why.
    """
    return live_device_count(session, person_id) > 0


def list_devices(session: Session, person_id: str) -> Sequence[DeviceSession]:
    """Newest first. Revoked sessions are included so the Steward can see the history."""
    return (
        session.execute(
            sa.select(DeviceSession)
            .where(DeviceSession.person_id == person_id)
            .order_by(DeviceSession.created_at.desc())
        )
        .scalars()
        .all()
    )


def get_device(session: Session, device_session_id: str) -> DeviceSession:
    device = session.get(DeviceSession, device_session_id)
    if device is None:
        raise PersonNotFoundError("We couldn't find that device.")
    return device


def rename_device(session: Session, *, device_session_id: str, label: str) -> DeviceSession:
    """Steward override of the UA-derived label — see `auth.sessions.device_label`.

    Refused for a revoked device: the admin page already lists those read-only, and the API
    matches so it cannot do what the UI hides (decision recorded 2026-12-17).
    """
    device = get_device(session, device_session_id)
    if device.revoked_at is not None:
        raise DeviceRevokedError("That device is already signed out, so its name can't be changed.")
    device.label = label
    session.commit()
    return device


def list_audiences(session: Session, journal_id: str) -> Sequence[Audience]:
    return (
        session.execute(
            sa.select(Audience).where(Audience.journal_id == journal_id).order_by(Audience.name)
        )
        .scalars()
        .all()
    )


def audience_member_ids(session: Session, audience_id: str) -> Sequence[str]:
    """Who is in this group, as far as anybody is shown. Removed people are left out.

    Paired with `set_audience_members`, which is replace-all: if this read hid a removed member
    but that write took its `person_ids` as the whole truth, the Steward's next save of *any*
    change to this group would delete a membership nobody chose to remove — and `restore_person`
    would then hand the person back their grant but not their group. The two functions are one
    decision; do not change either alone.
    """
    return (
        session.execute(
            sa.select(AudienceMember.person_id)
            .join(Person, Person.id == AudienceMember.person_id)
            .where(AudienceMember.audience_id == audience_id, Person.removed_at.is_(None))
        )
        .scalars()
        .all()
    )


def create_audience(session: Session, *, journal_id: str, name: str) -> Audience:
    journal = get_journal(session, journal_id)
    audience = Audience(journal_id=journal.id, name=name)
    session.add(audience)
    session.commit()
    logger.info("Created audience %s on journal %s", audience.id, journal.id)
    return audience


def rename_audience(session: Session, *, audience_id: str, name: str) -> Audience:
    audience = get_audience(session, audience_id)
    audience.name = name
    session.commit()
    return audience


def audience_shared_entry_count(session: Session, audience_id: str) -> int:
    """How many entries name this audience in a `custom`-visibility share.

    Surfaced to the Steward before a delete, since those shares are removed along with the
    audience — the one consequence deleting a group has on an entry's visibility.
    """
    return session.execute(
        sa.select(sa.func.count(sa.distinct(EntryShare.entry_id))).where(
            EntryShare.audience_id == audience_id
        )
    ).scalar_one()


def delete_audience(session: Session, *, audience_id: str) -> None:
    """Remove a group entirely.

    An accepted exception to the no-hard-deletes invariant: an audience is a sharing
    label, not a memory, so nothing here needs a trash window. Blocked while it is a
    journal's standing default — deleting it out from under `Journal.default_audience_id`
    would make every `standing` entry invisible to everyone (`visibility.py`'s
    `in_default_audience` join simply stops matching), which is the same failure mode as
    a null default but arrived at silently. `EntryShare` and `AudienceMember` rows naming
    this audience are cleared first: FKs are enforced (`db.py`'s `PRAGMA foreign_keys=ON`)
    and neither has an `ON DELETE CASCADE`, so the audience row cannot go while they exist.
    """
    audience = get_audience(session, audience_id)
    journal = get_journal(session, audience.journal_id)
    if journal.default_audience_id == audience_id:
        raise DefaultAudienceInUseError(
            "This group is the standing default — choose a different one first."
        )

    if audience_shared_entry_count(session, audience_id) > 0:
        mark_reach_changed(session, audience_member_person_ids(session, audience_id))
    session.execute(sa.delete(EntryShare).where(EntryShare.audience_id == audience_id))
    session.execute(sa.delete(AudienceMember).where(AudienceMember.audience_id == audience_id))
    session.delete(audience)
    session.commit()
    logger.info("Deleted audience %s from journal %s", audience_id, journal.id)


def set_audience_members(
    session: Session, *, audience_id: str, person_ids: Sequence[str]
) -> Audience:
    """Replace-all membership. Every person must already hold a grant on this journal.

    Removed people are outside this call entirely — see `audience_member_ids`.
    """
    audience = get_audience(session, audience_id)
    _require_grants_on(session, journal_id=audience.journal_id, person_ids=person_ids)

    # Only rows for people who are NOT removed. A removed member's row is invisible to
    # `audience_member_ids`, so it is absent from the `person_ids` this replace-all receives —
    # and treating that absence as "take them out of the group" would destroy a membership the
    # Steward never saw, let alone chose to change. Their row simply is not this call's business.
    current = {
        member.person_id: member
        for member in session.execute(
            sa.select(AudienceMember)
            .join(Person, Person.id == AudienceMember.person_id)
            .where(AudienceMember.audience_id == audience_id, Person.removed_at.is_(None))
        ).scalars()
    }
    wanted = set(person_ids)
    removed = current.keys() - wanted
    added = wanted - current.keys()
    for person_id in removed:
        session.delete(current[person_id])
    for person_id in added:
        session.add(AudienceMember(audience_id=audience_id, person_id=person_id))
    if (added or removed) and audience_reaches_entries(session, audience):
        mark_reach_changed(session, added | removed)

    session.commit()
    logger.info("Set %d members on audience %s", len(wanted), audience_id)
    return audience


def _require_grants_on(session: Session, *, journal_id: str, person_ids: Sequence[str]) -> None:
    """An audience may only contain people who can already see the journal at all."""
    if not person_ids:
        return
    granted = set(
        session.execute(
            sa.select(Grant.person_id).where(
                Grant.journal_id == journal_id, Grant.person_id.in_(list(person_ids))
            )
        )
        .scalars()
        .all()
    )
    journaler_id = get_journal(session, journal_id).journaler_person_id
    ungranted = [
        person_id
        for person_id in person_ids
        if person_id not in granted and person_id != journaler_id
    ]
    if ungranted:
        logger.warning("Rejected audience members without a grant on journal %s", journal_id)
        raise InvalidAudienceError("Those people can't be added to this group.")


def set_default_audience(session: Session, *, journal_id: str, audience_id: str | None) -> Journal:
    """Set the standing default.

    `journal.default_audience_id` is deliberately not a FK (it would close a reference
    cycle SQLite cannot express), so this ownership check is the only thing standing
    between a typo and another journal's audience receiving standing entries.
    """
    journal = get_journal(session, journal_id)
    if audience_id is not None:
        _require_audiences_of(session, journal_id=journal.id, audience_ids=[audience_id])
    old = journal.default_audience_id
    if old != audience_id:
        # People in both groups keep standing access, so only the symmetric difference resyncs.
        before = set(audience_member_person_ids(session, old)) if old is not None else set()
        after = set(audience_member_person_ids(session, audience_id)) if audience_id else set()
        mark_reach_changed(session, before ^ after)
    journal.default_audience_id = audience_id
    session.commit()
    logger.info("Journal %s default audience is now %s", journal.id, audience_id)
    return journal
