"""Life-fact domain service: the singleton-role upsert, guards, and suggest/confirm split.

Uses `db_session` (a real migrated session with the rev-stamping listener) and the shared
`factories`. Every rule the plan lists carries its own test here.
"""

import pytest
from factories import make_grant, make_journal, make_person
from sqlalchemy.orm import Session

from evertold.facts import service
from evertold.journals.service import (
    ConflictStateError,
    ForbiddenError,
    InvalidShareTargetError,
    NotFoundError,
)
from evertold.models import LifeFactKind, LifeFactStatus, Person, Relation
from evertold.models.base import new_id
from evertold.prompts.facts import build_context


def _journaler_and_journal(session: Session) -> tuple[Person, object]:
    journaler = make_person(session, name="Marjorie")
    journal = make_journal(session, journaler)
    return journaler, journal


def test_upsert_creates_confirmed_fact(db_session: Session) -> None:
    journaler, journal = _journaler_and_journal(db_session)
    fact = service.upsert_fact(
        db_session,
        journaler.id,
        journal.id,
        kind=LifeFactKind.person,
        name="Marjorie",
        role="self",
        birth_year=1942,
    )
    assert fact.status is LifeFactStatus.confirmed
    assert fact.rev >= 1
    assert fact.birth_year == 1942


def test_upsert_self_role_is_singleton(db_session: Session) -> None:
    journaler, journal = _journaler_and_journal(db_session)
    first = service.upsert_fact(
        db_session, journaler.id, journal.id, kind=LifeFactKind.person, name="Marjorie", role="self"
    )
    second = service.upsert_fact(
        db_session, journaler.id, journal.id, kind=LifeFactKind.person, name="Marge", role="self"
    )
    assert second.id == first.id
    assert second.name == "Marge"
    live = [f for f in service.list_facts(db_session, journal.id) if f.role == "self"]
    assert len(live) == 1


def test_upsert_hometown_role_is_singleton(db_session: Session) -> None:
    journaler, journal = _journaler_and_journal(db_session)
    service.upsert_fact(
        db_session,
        journaler.id,
        journal.id,
        kind=LifeFactKind.place,
        name="Dayton",
        role="hometown",
    )
    service.upsert_fact(
        db_session,
        journaler.id,
        journal.id,
        kind=LifeFactKind.place,
        name="Springfield",
        role="hometown",
    )
    live = [f for f in service.list_facts(db_session, journal.id) if f.role == "hometown"]
    assert len(live) == 1
    assert live[0].name == "Springfield"


def test_upsert_rejects_unknown_role(db_session: Session) -> None:
    journaler, journal = _journaler_and_journal(db_session)
    with pytest.raises(ConflictStateError):
        service.upsert_fact(
            db_session,
            journaler.id,
            journal.id,
            kind=LifeFactKind.freeform,
            name="Blue",
            role="favourite_colour",
        )


def test_upsert_strips_and_rejects_blank_name(db_session: Session) -> None:
    journaler, journal = _journaler_and_journal(db_session)
    with pytest.raises(ConflictStateError):
        service.upsert_fact(
            db_session, journaler.id, journal.id, kind=LifeFactKind.person, name="   "
        )


def test_upsert_rejects_implausible_birth_year(db_session: Session) -> None:
    journaler, journal = _journaler_and_journal(db_session)
    with pytest.raises(ConflictStateError):
        service.upsert_fact(
            db_session,
            journaler.id,
            journal.id,
            kind=LifeFactKind.person,
            name="Marjorie",
            role="self",
            birth_year=19,
        )


def test_upsert_rejects_death_before_birth(db_session: Session) -> None:
    journaler, journal = _journaler_and_journal(db_session)
    with pytest.raises(ConflictStateError):
        service.upsert_fact(
            db_session,
            journaler.id,
            journal.id,
            kind=LifeFactKind.person,
            name="Albert",
            relation=Relation.parent,
            birth_year=1942,
            death_year=1930,
        )


def test_upsert_accepts_client_minted_id(db_session: Session) -> None:
    journaler, journal = _journaler_and_journal(db_session)
    minted = new_id()
    fact = service.upsert_fact(
        db_session,
        journaler.id,
        journal.id,
        kind=LifeFactKind.person,
        name="Ruth",
        relation=Relation.sibling,
        fact_id=minted,
    )
    assert fact.id == minted


def test_upsert_forbidden_for_non_journaler(db_session: Session) -> None:
    _journaler, journal = _journaler_and_journal(db_session)
    stranger = make_person(db_session, name="Nosy")
    with pytest.raises((ForbiddenError, NotFoundError)):
        service.upsert_fact(
            db_session,
            stranger.id,
            journal.id,
            kind=LifeFactKind.person,
            name="Marjorie",
            role="self",
        )


def test_trash_is_soft_and_idempotent(db_session: Session) -> None:
    journaler, journal = _journaler_and_journal(db_session)
    fact = service.upsert_fact(
        db_session,
        journaler.id,
        journal.id,
        kind=LifeFactKind.person,
        name="Ruth",
        relation=Relation.sibling,
    )
    first = service.trash_fact(db_session, journaler.id, journal.id, fact.id)
    assert first.deleted_at is not None
    rev_after_trash = first.rev
    trashed_at = first.deleted_at
    second = service.trash_fact(db_session, journaler.id, journal.id, fact.id)
    assert second.rev == rev_after_trash
    assert second.deleted_at == trashed_at


def test_restore_clears_tombstone(db_session: Session) -> None:
    journaler, journal = _journaler_and_journal(db_session)
    fact = service.upsert_fact(
        db_session,
        journaler.id,
        journal.id,
        kind=LifeFactKind.person,
        name="Ruth",
        relation=Relation.sibling,
    )
    service.trash_fact(db_session, journaler.id, journal.id, fact.id)
    restored = service.restore_fact(db_session, journaler.id, journal.id, fact.id)
    assert restored.deleted_at is None


def test_list_facts_excludes_tombstoned(db_session: Session) -> None:
    journaler, journal = _journaler_and_journal(db_session)
    live = service.upsert_fact(
        db_session,
        journaler.id,
        journal.id,
        kind=LifeFactKind.person,
        name="Ann",
        relation=Relation.sibling,
    )
    trashed = service.upsert_fact(
        db_session,
        journaler.id,
        journal.id,
        kind=LifeFactKind.person,
        name="Bea",
        relation=Relation.sibling,
    )
    service.trash_fact(db_session, journaler.id, journal.id, trashed.id)
    ids = {f.id for f in service.list_facts(db_session, journal.id)}
    assert live.id in ids
    assert trashed.id not in ids


def test_confirmed_facts_excludes_suggestions(db_session: Session) -> None:
    journaler, journal = _journaler_and_journal(db_session)
    confirmed = service.upsert_fact(
        db_session,
        journaler.id,
        journal.id,
        kind=LifeFactKind.person,
        name="Ann",
        relation=Relation.sibling,
    )
    suggested = service.suggest_fact(
        db_session,
        journaler.id,
        journal.id,
        kind=LifeFactKind.person,
        name="Ruth",
        relation=Relation.sibling,
    )
    ids = {f.id for f in service.confirmed_facts(db_session, journal.id)}
    assert confirmed.id in ids
    assert suggested.id not in ids


def test_suggest_creates_suggested_status(db_session: Session) -> None:
    journaler, journal = _journaler_and_journal(db_session)
    viewer = make_person(db_session, name="Vera")
    make_grant(db_session, journal, viewer)
    fact = service.suggest_fact(
        db_session,
        viewer.id,
        journal.id,
        kind=LifeFactKind.person,
        name="Ruth",
        relation=Relation.sibling,
    )
    assert fact.status is LifeFactStatus.suggested
    assert fact.suggested_by_person_id == viewer.id


def test_suggest_requires_a_grant(db_session: Session) -> None:
    _journaler, journal = _journaler_and_journal(db_session)
    stranger = make_person(db_session, name="Nosy")
    with pytest.raises(NotFoundError):
        service.suggest_fact(
            db_session,
            stranger.id,
            journal.id,
            kind=LifeFactKind.person,
            name="Ruth",
            relation=Relation.sibling,
        )


def test_suggest_does_not_personalize(db_session: Session) -> None:
    journaler, journal = _journaler_and_journal(db_session)
    viewer = make_person(db_session, name="Vera")
    make_grant(db_session, journal, viewer)
    service.suggest_fact(
        db_session,
        viewer.id,
        journal.id,
        kind=LifeFactKind.person,
        name="Ruth",
        relation=Relation.sibling,
    )
    context = build_context(service.list_facts(db_session, journal.id))
    assert [ref.name for ref in context.collection("sibling")] == []


def test_confirm_flips_status_and_is_idempotent(db_session: Session) -> None:
    journaler, journal = _journaler_and_journal(db_session)
    viewer = make_person(db_session, name="Vera")
    make_grant(db_session, journal, viewer)
    suggestion = service.suggest_fact(
        db_session,
        viewer.id,
        journal.id,
        kind=LifeFactKind.person,
        name="Ruth",
        relation=Relation.sibling,
    )
    first = service.confirm_fact(db_session, journaler.id, journal.id, suggestion.id)
    assert first.status is LifeFactStatus.confirmed
    rev_after_confirm = first.rev
    second = service.confirm_fact(db_session, journaler.id, journal.id, suggestion.id)
    assert second.rev == rev_after_confirm


def test_confirm_requires_journaler(db_session: Session) -> None:
    journaler, journal = _journaler_and_journal(db_session)
    viewer = make_person(db_session, name="Vera")
    make_grant(db_session, journal, viewer)
    suggestion = service.suggest_fact(
        db_session,
        viewer.id,
        journal.id,
        kind=LifeFactKind.person,
        name="Ruth",
        relation=Relation.sibling,
    )
    with pytest.raises((ForbiddenError, NotFoundError)):
        service.confirm_fact(db_session, viewer.id, journal.id, suggestion.id)


def test_dismiss_suggestion_soft_deletes(db_session: Session) -> None:
    journaler, journal = _journaler_and_journal(db_session)
    viewer = make_person(db_session, name="Vera")
    make_grant(db_session, journal, viewer)
    suggestion = service.suggest_fact(
        db_session,
        viewer.id,
        journal.id,
        kind=LifeFactKind.person,
        name="Ruth",
        relation=Relation.sibling,
    )
    dismissed = service.dismiss_suggestion(db_session, journaler.id, journal.id, suggestion.id)
    assert dismissed.deleted_at is not None
    assert dismissed.status is LifeFactStatus.suggested


def test_dismiss_refuses_confirmed_fact(db_session: Session) -> None:
    journaler, journal = _journaler_and_journal(db_session)
    fact = service.upsert_fact(
        db_session,
        journaler.id,
        journal.id,
        kind=LifeFactKind.person,
        name="Ann",
        relation=Relation.sibling,
    )
    with pytest.raises(ConflictStateError):
        service.dismiss_suggestion(db_session, journaler.id, journal.id, fact.id)


# --- update_fact: merged-value validation and field-level guards ------------------------
#
# The plan calls out rule 4 by name: "update_fact validates against the MERGED result (a
# patch touching only death_year must still catch a wrong-way pair vs the stored
# birth_year)". None of the original 20 tests ever called `update_fact` — this block closes
# that gap.


def test_update_fact_patches_only_named_field(db_session: Session) -> None:
    journaler, journal = _journaler_and_journal(db_session)
    fact = service.upsert_fact(
        db_session,
        journaler.id,
        journal.id,
        kind=LifeFactKind.person,
        name="Ruth",
        relation=Relation.sibling,
        birth_year=1945,
    )
    rev_before = fact.rev
    updated = service.update_fact(
        db_session, journaler.id, journal.id, fact.id, fields={"name": "Ruthie"}
    )
    assert updated.id == fact.id
    assert updated.name == "Ruthie"
    assert updated.birth_year == 1945  # untouched field survives a set-only patch
    assert updated.rev > rev_before


def test_update_fact_validates_merged_death_year_against_stored_birth_year(
    db_session: Session,
) -> None:
    """A patch that only sends death_year must be checked against the *stored* birth_year."""
    journaler, journal = _journaler_and_journal(db_session)
    fact = service.upsert_fact(
        db_session,
        journaler.id,
        journal.id,
        kind=LifeFactKind.person,
        name="Albert",
        relation=Relation.parent,
        birth_year=1942,
    )
    with pytest.raises(ConflictStateError):
        service.update_fact(
            db_session, journaler.id, journal.id, fact.id, fields={"death_year": 1930}
        )


def test_update_fact_validates_merged_end_year_against_stored_start_year(
    db_session: Session,
) -> None:
    journaler, journal = _journaler_and_journal(db_session)
    fact = service.upsert_fact(
        db_session,
        journaler.id,
        journal.id,
        kind=LifeFactKind.event,
        name="Army service",
        start_year=1965,
    )
    with pytest.raises(ConflictStateError):
        service.update_fact(
            db_session, journaler.id, journal.id, fact.id, fields={"end_year": 1960}
        )


def test_update_fact_rejects_unknown_role(db_session: Session) -> None:
    journaler, journal = _journaler_and_journal(db_session)
    fact = service.upsert_fact(
        db_session,
        journaler.id,
        journal.id,
        kind=LifeFactKind.person,
        name="Ann",
        relation=Relation.sibling,
    )
    with pytest.raises(ConflictStateError):
        service.update_fact(
            db_session, journaler.id, journal.id, fact.id, fields={"role": "favourite_colour"}
        )


def test_update_fact_rejects_blank_name(db_session: Session) -> None:
    journaler, journal = _journaler_and_journal(db_session)
    fact = service.upsert_fact(
        db_session,
        journaler.id,
        journal.id,
        kind=LifeFactKind.person,
        name="Ann",
        relation=Relation.sibling,
    )
    with pytest.raises(ConflictStateError):
        service.update_fact(db_session, journaler.id, journal.id, fact.id, fields={"name": "   "})


def test_update_fact_rejects_trashed_fact(db_session: Session) -> None:
    journaler, journal = _journaler_and_journal(db_session)
    fact = service.upsert_fact(
        db_session,
        journaler.id,
        journal.id,
        kind=LifeFactKind.person,
        name="Ann",
        relation=Relation.sibling,
    )
    service.trash_fact(db_session, journaler.id, journal.id, fact.id)
    with pytest.raises(ConflictStateError):
        service.update_fact(db_session, journaler.id, journal.id, fact.id, fields={"name": "Annie"})


def test_update_fact_rejects_unknown_field(db_session: Session) -> None:
    """The schema should reject an unknown key before this ever runs; the service's own
    belt-and-braces check must still fire for a direct (e.g. sync push) caller."""
    journaler, journal = _journaler_and_journal(db_session)
    fact = service.upsert_fact(
        db_session,
        journaler.id,
        journal.id,
        kind=LifeFactKind.person,
        name="Ann",
        relation=Relation.sibling,
    )
    with pytest.raises(InvalidShareTargetError):
        service.update_fact(
            db_session, journaler.id, journal.id, fact.id, fields={"status": "suggested"}
        )


def test_update_fact_role_patch_refuses_when_role_already_held(db_session: Session) -> None:
    """`PATCH {"role": "self"}` on an unrelated fact must honour the singleton just as
    `upsert_fact` does: with a live `self` already on file it is refused (ConflictStateError),
    never allowed to mint a second holder. Rule 2: the caller "never gets a second `self`"."""
    journaler, journal = _journaler_and_journal(db_session)
    service.upsert_fact(
        db_session, journaler.id, journal.id, kind=LifeFactKind.person, name="Marjorie", role="self"
    )
    other = service.upsert_fact(
        db_session,
        journaler.id,
        journal.id,
        kind=LifeFactKind.person,
        name="Ruth",
        relation=Relation.sibling,
    )
    with pytest.raises(ConflictStateError):
        service.update_fact(db_session, journaler.id, journal.id, other.id, fields={"role": "self"})
    live_self = [f for f in service.list_facts(db_session, journal.id) if f.role == "self"]
    assert len(live_self) == 1


def test_confirm_fact_refuses_suggested_role_when_slot_taken(db_session: Session) -> None:
    """A Viewer may `suggest_fact(role="self", ...)`, but confirming it while the Journaler
    already holds `self` must be refused (ConflictStateError) rather than mint a second live
    holder. The suggestion is left untouched (still `suggested`) so the Steward can dismiss it
    or trash the existing fact first."""
    journaler, journal = _journaler_and_journal(db_session)
    viewer = make_person(db_session, name="Vera")
    make_grant(db_session, journal, viewer)
    service.upsert_fact(
        db_session, journaler.id, journal.id, kind=LifeFactKind.person, name="Marjorie", role="self"
    )
    suggestion = service.suggest_fact(
        db_session, viewer.id, journal.id, kind=LifeFactKind.person, name="Impostor", role="self"
    )
    with pytest.raises(ConflictStateError):
        service.confirm_fact(db_session, journaler.id, journal.id, suggestion.id)
    # Only confirmed facts hold the slot; the still-suggested "Impostor" also carries role=self
    # but is not a holder, so count confirmed holders rather than every fact with the role.
    confirmed_self = [
        f for f in service.confirmed_facts(db_session, journal.id) if f.role == "self"
    ]
    assert len(confirmed_self) == 1
    assert (
        service.get_fact(db_session, journaler.id, journal.id, suggestion.id).status
        is LifeFactStatus.suggested
    )


def test_confirm_fact_accepts_suggested_role_when_slot_free(db_session: Session) -> None:
    """The happy path the guard must not break: a suggested singleton role with no existing
    holder confirms into the slot normally."""
    journaler, journal = _journaler_and_journal(db_session)
    viewer = make_person(db_session, name="Vera")
    make_grant(db_session, journal, viewer)
    suggestion = service.suggest_fact(
        db_session, viewer.id, journal.id, kind=LifeFactKind.place, name="Dayton", role="hometown"
    )
    confirmed = service.confirm_fact(db_session, journaler.id, journal.id, suggestion.id)
    assert confirmed.status is LifeFactStatus.confirmed
    live_hometown = [f for f in service.list_facts(db_session, journal.id) if f.role == "hometown"]
    assert [f.id for f in live_hometown] == [suggestion.id]


# --- singleton-role upsert: trashed-holder and fact_id interactions ---------------------


def test_upsert_self_role_creates_fresh_row_after_prior_holder_trashed(
    db_session: Session,
) -> None:
    """`_resolve_upsert_target`'s role query filters `deleted_at.is_(None)`, so trashing the
    live `self` holder and then upserting a new `self` must mint a fresh row rather than
    resurrecting the tombstoned one — the trashed row must stay trashed and out of the
    singleton's way."""
    journaler, journal = _journaler_and_journal(db_session)
    original = service.upsert_fact(
        db_session, journaler.id, journal.id, kind=LifeFactKind.person, name="Marjorie", role="self"
    )
    service.trash_fact(db_session, journaler.id, journal.id, original.id)

    fresh = service.upsert_fact(
        db_session, journaler.id, journal.id, kind=LifeFactKind.person, name="Marge", role="self"
    )
    assert fresh.id != original.id
    assert fresh.deleted_at is None

    all_self_rows = service.list_facts(db_session, journal.id, include_suggested=True)
    # list_facts already excludes tombstones, so query directly for the original to confirm
    # it is untouched rather than silently revived.
    still_trashed = service.get_fact(
        db_session, journaler.id, journal.id, original.id, allow_trashed=True
    )
    assert still_trashed.deleted_at is not None
    assert still_trashed.name == "Marjorie"
    assert [f.id for f in all_self_rows if f.role == "self"] == [fresh.id]


def test_upsert_ignores_differing_fact_id_when_role_already_held(db_session: Session) -> None:
    """Rule 2: "`fact_id`, when supplied and different, is ignored in that case and logged."
    The original singleton test never exercises this — it never passes a `fact_id` on the
    second call. Here a client-minted id is supplied but a live `self` holder already
    exists, so the holder must win and the supplied id must not appear anywhere."""
    journaler, journal = _journaler_and_journal(db_session)
    holder = service.upsert_fact(
        db_session, journaler.id, journal.id, kind=LifeFactKind.person, name="Marjorie", role="self"
    )
    decoy_id = new_id()
    result = service.upsert_fact(
        db_session,
        journaler.id,
        journal.id,
        kind=LifeFactKind.person,
        name="Marge",
        role="self",
        fact_id=decoy_id,
    )
    assert result.id == holder.id
    assert result.id != decoy_id
    assert db_session.get(type(holder), decoy_id) is None


def test_upsert_with_fact_id_of_trashed_row_revives_content_without_clearing_tombstone(
    db_session: Session,
) -> None:
    """Hardening finding, not currently reachable via the REST surface (`LifeFactCreate`
    carries no `fact_id` field — only phase 4's internal sync-push caller could hit this).
    `_resolve_upsert_target`'s `fact_id` branch has no `deleted_at` filter, so an upsert
    naming a trashed fact's id updates that row's content in place but leaves `deleted_at`
    set: the write reports success yet the fact stays invisible until explicitly restored.
    Documenting current behaviour so phase 4 does not assume `fact_id` upserts always land
    on a live-or-fresh row."""
    journaler, journal = _journaler_and_journal(db_session)
    fact = service.upsert_fact(
        db_session,
        journaler.id,
        journal.id,
        kind=LifeFactKind.person,
        name="Bea",
        relation=Relation.sibling,
    )
    service.trash_fact(db_session, journaler.id, journal.id, fact.id)

    revived = service.upsert_fact(
        db_session,
        journaler.id,
        journal.id,
        kind=LifeFactKind.person,
        name="Bea-updated",
        relation=Relation.sibling,
        fact_id=fact.id,
    )
    assert revived.id == fact.id
    assert revived.name == "Bea-updated"
    assert revived.deleted_at is not None  # still trashed despite the "successful" upsert


# --- year boundaries: agemath's plausible-birth-year window, and equal-not-reversed pairs


def test_upsert_accepts_birth_year_at_min_plausible_boundary(db_session: Session) -> None:
    journaler, journal = _journaler_and_journal(db_session)
    fact = service.upsert_fact(
        db_session,
        journaler.id,
        journal.id,
        kind=LifeFactKind.person,
        name="Ancestor",
        relation=Relation.other,
        birth_year=1800,
    )
    assert fact.birth_year == 1800


def test_upsert_rejects_birth_year_just_below_min_plausible_boundary(
    db_session: Session,
) -> None:
    journaler, journal = _journaler_and_journal(db_session)
    with pytest.raises(ConflictStateError):
        service.upsert_fact(
            db_session,
            journaler.id,
            journal.id,
            kind=LifeFactKind.person,
            name="Ancestor",
            relation=Relation.other,
            birth_year=1799,
        )


def test_upsert_accepts_birth_year_at_max_plausible_boundary(db_session: Session) -> None:
    """The mirror of the min-boundary test above: `agemath.is_plausible_birth_year` is generous
    at 3000 by design (it exists to catch a typo, not to police the future), and that generosity
    must actually be reachable through the service, not just the pure function."""
    journaler, journal = _journaler_and_journal(db_session)
    fact = service.upsert_fact(
        db_session,
        journaler.id,
        journal.id,
        kind=LifeFactKind.person,
        name="Descendant",
        relation=Relation.other,
        birth_year=3000,
    )
    assert fact.birth_year == 3000


def test_upsert_rejects_birth_year_just_above_max_plausible_boundary(
    db_session: Session,
) -> None:
    journaler, journal = _journaler_and_journal(db_session)
    with pytest.raises(ConflictStateError):
        service.upsert_fact(
            db_session,
            journaler.id,
            journal.id,
            kind=LifeFactKind.person,
            name="Descendant",
            relation=Relation.other,
            birth_year=3001,
        )


def test_upsert_accepts_equal_death_and_birth_year(db_session: Session) -> None:
    """Only strictly-before is rejected; dying the year you were born is tragic, not invalid."""
    journaler, journal = _journaler_and_journal(db_session)
    fact = service.upsert_fact(
        db_session,
        journaler.id,
        journal.id,
        kind=LifeFactKind.person,
        name="Infant",
        relation=Relation.sibling,
        birth_year=1930,
        death_year=1930,
    )
    assert fact.birth_year == fact.death_year == 1930


def test_upsert_accepts_equal_start_and_end_year(db_session: Session) -> None:
    journaler, journal = _journaler_and_journal(db_session)
    fact = service.upsert_fact(
        db_session,
        journaler.id,
        journal.id,
        kind=LifeFactKind.event,
        name="One-year posting",
        start_year=1970,
        end_year=1970,
    )
    assert fact.start_year == fact.end_year == 1970


@pytest.mark.parametrize("field", ["death_year", "start_year", "end_year"])
def test_every_year_field_is_bounded_not_only_birth_year(db_session: Session, field: str) -> None:
    """A lone `death_year`/`start_year`/`end_year` gets the same window as `birth_year`.

    The REST schemas bound all four, but the sync push path reaches `_validate_fact` without
    them — it coerces a year to an int and stops — so this is the only guard standing between
    a queued op and `death_year = 99999` reaching the era maths.
    """
    journaler, journal = _journaler_and_journal(db_session)
    with pytest.raises(ConflictStateError):
        service.upsert_fact(
            db_session,
            journaler.id,
            journal.id,
            kind=LifeFactKind.person,
            name="Ancestor",
            relation=Relation.other,
            **{field: 99999},
        )


def test_status_enum_identity_survives_db_round_trip(db_session: Session) -> None:
    """The highest-risk area the plan flags: `fact.status is LifeFactStatus.confirmed` /
    `is LifeFactStatus.suggested` comparisons appear in `confirm_fact` and
    `dismiss_suggestion`. `expire_all` forces SQLAlchemy to reload `status` from the raw DB
    string rather than reuse the cached Python object, proving the round-tripped value is
    still the canonical enum member (not just an equal-but-distinct one)."""
    journaler, journal = _journaler_and_journal(db_session)
    fact = service.upsert_fact(
        db_session,
        journaler.id,
        journal.id,
        kind=LifeFactKind.person,
        name="Ann",
        relation=Relation.sibling,
    )
    db_session.expire_all()
    reloaded = service.get_fact(db_session, journaler.id, journal.id, fact.id)
    assert reloaded.status is LifeFactStatus.confirmed
