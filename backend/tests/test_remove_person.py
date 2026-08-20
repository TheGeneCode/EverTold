"""`people/service.py::remove_person` / `restore_person`, and the auth/mail chokepoints
(`auth/deps.py::resolve_current_person`, `api/auth.py::login`/`claim`, `mail/prefs.py::may_send`)
that make removal actually end access.
"""

import pytest
from factories import (
    STEWARD_PASSWORD,
    make_audience,
    make_entry,
    make_grant,
    make_journal,
    make_link,
    make_person,
    make_steward,
    share_entry,
    steward_client,
)
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from evertold.auth.sessions import create_device_session
from evertold.config import get_settings
from evertold.mail.prefs import may_send
from evertold.models import (
    AudienceMember,
    Cadence,
    EntryShare,
    Grant,
    Journal,
    LinkPurpose,
    Person,
)
from evertold.models.base import utcnow
from evertold.people import service as people_service
from evertold.people.service import LastStewardError, PersonNotFoundError, SelfRemovalError

_LOGIN = "/api/auth/login"
_CLAIM = "/api/auth/claim"
_ME = "/api/auth/me"


# --- remove_person -------------------------------------------------------------------------


def test_remove_person_stamps_removed_at(db_session: Session) -> None:
    viewer = make_person(db_session, name="V")
    actor = make_steward(db_session)

    people_service.remove_person(db_session, person_id=viewer.id, actor_person_id=actor.id)
    db_session.refresh(viewer)
    first_stamp = viewer.removed_at
    assert first_stamp is not None

    people_service.remove_person(db_session, person_id=viewer.id, actor_person_id=actor.id)
    db_session.refresh(viewer)
    assert viewer.removed_at == first_stamp


def test_remove_person_keeps_grants_and_memberships(db_session: Session) -> None:
    journaler = make_person(db_session, name="J")
    journal = make_journal(db_session, journaler)
    viewer = make_person(db_session, name="V")
    grant = make_grant(db_session, journal, viewer)
    entry = make_entry(db_session, journal)
    actor = make_steward(db_session)
    audience = make_audience(db_session, journal, [viewer])
    share = share_entry(db_session, entry, audience=audience)

    people_service.remove_person(db_session, person_id=viewer.id, actor_person_id=actor.id)

    assert db_session.get(Grant, {"journal_id": journal.id, "person_id": viewer.id}) is not None
    assert (
        db_session.get(AudienceMember, {"audience_id": audience.id, "person_id": viewer.id})
        is not None
    )
    assert db_session.get(EntryShare, share.id) is not None
    assert grant is not None  # sanity: the fixture actually created one


def test_remove_person_revokes_every_session(db_session: Session) -> None:
    viewer = make_person(db_session, name="V")
    actor = make_steward(db_session)
    device_a, _ = create_device_session(db_session, viewer, label="Phone")
    device_b, _ = create_device_session(db_session, viewer, label="Tablet")

    people_service.remove_person(db_session, person_id=viewer.id, actor_person_id=actor.id)

    db_session.refresh(device_a)
    db_session.refresh(device_b)
    assert device_a.revoked_at is not None
    assert device_b.revoked_at is not None


def test_remove_person_burns_unused_links(db_session: Session) -> None:
    viewer = make_person(db_session, name="V")
    actor = make_steward(db_session)
    claim_token, _ = make_link(db_session, viewer, purpose=LinkPurpose.claim)
    invite_token, _ = make_link(db_session, viewer, purpose=LinkPurpose.invite)
    used_token, _ = make_link(db_session, viewer, purpose=LinkPurpose.claim, used=True)
    original_used_at = used_token.used_at

    people_service.remove_person(db_session, person_id=viewer.id, actor_person_id=actor.id)

    db_session.refresh(claim_token)
    db_session.refresh(invite_token)
    db_session.refresh(used_token)
    assert claim_token.used_at is not None
    assert invite_token.used_at is not None
    assert used_token.used_at == original_used_at


def test_remove_journaler_retires_journal(db_session: Session) -> None:
    journaler = make_person(db_session, name="J")
    journal = make_journal(db_session, journaler)
    journal.cadence = Cadence.weekly
    db_session.commit()
    entries = [make_entry(db_session, journal) for _ in range(2)]
    actor = make_steward(db_session)

    people_service.remove_person(db_session, person_id=journaler.id, actor_person_id=actor.id)

    db_session.refresh(journal)
    assert journal.retired_at is not None
    assert journal.cadence is Cadence.off
    for entry in entries:
        db_session.refresh(entry)
        assert entry.deleted_at is None


def test_remove_viewer_retires_nothing(db_session: Session) -> None:
    other_journaler = make_person(db_session, name="Other")
    other_journal = make_journal(db_session, other_journaler)
    viewer = make_person(db_session, name="V")
    make_grant(db_session, other_journal, viewer)
    actor = make_steward(db_session)

    people_service.remove_person(db_session, person_id=viewer.id, actor_person_id=actor.id)

    retired = (
        db_session.execute(select(Journal).where(Journal.retired_at.is_not(None))).scalars().all()
    )
    assert retired == []


def test_remove_last_live_steward_refused(db_session: Session) -> None:
    """Removing one of two live Stewards leaves one live — fine. Removing that last one
    (even with the now-removed Steward as the nominal actor) must be refused."""
    steward_a = make_steward(db_session, name="A")
    steward_b = make_steward(db_session, name="B")

    people_service.remove_person(db_session, person_id=steward_b.id, actor_person_id=steward_a.id)

    with pytest.raises(LastStewardError):
        people_service.remove_person(
            db_session, person_id=steward_a.id, actor_person_id=steward_b.id
        )


def test_remove_last_steward_counts_removed_stewards_as_gone(db_session: Session) -> None:
    """A removed Steward still has `is_steward = True` (that is what makes `restore_person` a
    true undo) — `_live_steward_count` must filter on `removed_at`, not just the flag, or a
    removed Steward would wrongly look like cover for removing the one Steward left standing."""
    steward_a = make_steward(db_session, name="A")
    steward_b = make_steward(db_session, name="B")
    people_service.remove_person(db_session, person_id=steward_a.id, actor_person_id=steward_b.id)

    with pytest.raises(LastStewardError):
        people_service.remove_person(
            db_session, person_id=steward_b.id, actor_person_id=steward_a.id
        )


def test_remove_self_refused(db_session: Session) -> None:
    steward = make_steward(db_session)

    with pytest.raises(SelfRemovalError):
        people_service.remove_person(db_session, person_id=steward.id, actor_person_id=steward.id)


def test_remove_person_unknown_id_raises_person_not_found(db_session: Session) -> None:
    actor = make_steward(db_session)

    with pytest.raises(PersonNotFoundError):
        people_service.remove_person(db_session, person_id="nope", actor_person_id=actor.id)


def test_remove_steward_with_bogus_actor_id_does_not_crash_or_falsely_count_as_last(
    db_session: Session,
) -> None:
    """`_removal_block` compares `actor_person_id` by value only — it never looks the actor
    up as a real `Person`. A bogus id (a stale value from an already-removed session, say)
    must not accidentally exclude nothing-real from `_live_steward_count` in a way that
    either crashes or wrongly reports "last steward" when a real second Steward is standing
    right there."""
    steward_a = make_steward(db_session, name="A")
    make_steward(db_session, name="B")  # live cover, excluded from nothing by the bogus id

    result = people_service.remove_person(
        db_session, person_id=steward_a.id, actor_person_id="not-a-real-person-id"
    )

    assert result.removed_at is not None


def test_remove_person_twice_on_journaler_keeps_first_retired_at_stamp(
    db_session: Session,
) -> None:
    """`person.removed_at` idempotency is already covered; `journal.retired_at` needs its own
    check — a second `remove_person` call must not move the retirement stamp either."""
    journaler = make_person(db_session, name="J")
    journal = make_journal(db_session, journaler)
    actor = make_steward(db_session)

    people_service.remove_person(db_session, person_id=journaler.id, actor_person_id=actor.id)
    db_session.refresh(journal)
    first_retired_at = journal.retired_at
    assert first_retired_at is not None

    people_service.remove_person(db_session, person_id=journaler.id, actor_person_id=actor.id)
    db_session.refresh(journal)
    assert journal.retired_at == first_retired_at


def test_remove_person_forces_cadence_off_even_if_journal_already_retired(
    db_session: Session,
) -> None:
    """`written.cadence = Cadence.off` is unconditional, unlike the `retired_at is None` guard
    right above it. Simulate a journal that arrives already retired (a stamp set some other
    way, or a re-entrant call) with `cadence` never touched, and confirm the pre-existing
    stamp survives while cadence still gets forced off."""
    journaler = make_person(db_session, name="J")
    journal = make_journal(db_session, journaler)
    journal.cadence = Cadence.weekly
    pre_existing_stamp = utcnow()
    journal.retired_at = pre_existing_stamp
    db_session.commit()
    actor = make_steward(db_session)

    people_service.remove_person(db_session, person_id=journaler.id, actor_person_id=actor.id)

    db_session.refresh(journal)
    assert journal.retired_at == pre_existing_stamp
    assert journal.cadence is Cadence.off


# --- restore_person --------------------------------------------------------------------------


def test_restore_person_is_a_true_undo(db_session: Session) -> None:
    journaler = make_person(db_session, name="J")
    journal = make_journal(db_session, journaler)
    journal.cadence = Cadence.weekly
    db_session.commit()
    viewer = make_person(db_session, name="V")
    grant = make_grant(db_session, journal, viewer)
    audience = make_audience(db_session, journal, [viewer])
    actor = make_steward(db_session)

    people_service.remove_person(db_session, person_id=journaler.id, actor_person_id=actor.id)
    db_session.refresh(journal)
    assert journal.retired_at is not None

    people_service.restore_person(db_session, person_id=journaler.id)

    db_session.refresh(journaler)
    db_session.refresh(journal)
    assert journaler.removed_at is None
    assert journal.retired_at is None
    assert db_session.get(Grant, {"journal_id": journal.id, "person_id": viewer.id}) is not None
    assert (
        db_session.get(AudienceMember, {"audience_id": audience.id, "person_id": viewer.id})
        is not None
    )
    assert journal.cadence is Cadence.off
    assert grant is not None  # sanity


def test_restore_person_leaves_sessions_revoked(db_session: Session) -> None:
    journaler = make_person(db_session, name="J")
    make_journal(db_session, journaler)
    device, _ = create_device_session(db_session, journaler, label="Phone")
    actor = make_steward(db_session)

    people_service.remove_person(db_session, person_id=journaler.id, actor_person_id=actor.id)
    people_service.restore_person(db_session, person_id=journaler.id)

    db_session.refresh(device)
    assert device.revoked_at is not None


def test_restore_person_on_live_person_is_a_noop(db_session: Session) -> None:
    person = make_person(db_session, name="P")

    result = people_service.restore_person(db_session, person_id=person.id)

    assert result.id == person.id
    assert result.removed_at is None


def test_restore_person_unknown_id_raises_person_not_found(db_session: Session) -> None:
    with pytest.raises(PersonNotFoundError):
        people_service.restore_person(db_session, person_id="nope")


def test_restore_person_on_live_journaler_leaves_journal_untouched(db_session: Session) -> None:
    """The no-op path returns before the function ever looks at a journal — confirm that
    holds even when the person writes one, so a live Journaler's cadence and retirement
    state are never spuriously touched by a stray `restore_person` call."""
    journaler = make_person(db_session, name="J")
    journal = make_journal(db_session, journaler)
    journal.cadence = Cadence.weekly
    db_session.commit()

    result = people_service.restore_person(db_session, person_id=journaler.id)

    db_session.refresh(journal)
    assert result.removed_at is None
    assert journal.retired_at is None
    assert journal.cadence is Cadence.weekly


# --- removal_impact --------------------------------------------------------------------------


def test_removal_impact_counts_entries_readers_and_reads(db_session: Session) -> None:
    journaler = make_person(db_session, name="J")
    journal = make_journal(db_session, journaler)
    for _ in range(3):
        make_entry(db_session, journal)
    trashed = make_entry(db_session, journal)
    trashed.deleted_at = utcnow()
    db_session.commit()
    make_grant(db_session, journal, make_person(db_session, name="V1"))
    make_grant(db_session, journal, make_person(db_session, name="V2"))

    other_journaler = make_person(db_session, name="Other")
    other_journal = make_journal(db_session, other_journaler)
    make_grant(db_session, other_journal, journaler)

    actor = make_steward(db_session)
    impact = people_service.removal_impact(
        db_session, person_id=journaler.id, actor_person_id=actor.id
    )

    assert impact.entry_count == 3
    assert impact.reader_count == 2
    assert impact.reads_count == 1
    assert impact.writes_journal_id == journal.id
    assert impact.blocked is None


def test_removal_impact_blocked_self_and_last_steward(db_session: Session) -> None:
    person = make_person(db_session, name="P")
    self_impact = people_service.removal_impact(
        db_session, person_id=person.id, actor_person_id=person.id
    )
    assert self_impact.blocked == "self"

    lone_steward = make_steward(db_session)
    other = make_person(db_session, name="Other")
    last_steward_impact = people_service.removal_impact(
        db_session, person_id=lone_steward.id, actor_person_id=other.id
    )
    assert last_steward_impact.blocked == "last_steward"


def test_removal_impact_unknown_id_raises_person_not_found(db_session: Session) -> None:
    actor = make_steward(db_session)

    with pytest.raises(PersonNotFoundError):
        people_service.removal_impact(db_session, person_id="nope", actor_person_id=actor.id)


def test_removal_impact_for_viewer_with_no_journal_of_their_own(db_session: Session) -> None:
    """A pure Viewer (no self-grant, no journal of their own) must report the "writes"
    fields as absent rather than crashing or defaulting to some other journal's counts."""
    other_journaler = make_person(db_session, name="Other")
    other_journal = make_journal(db_session, other_journaler)
    viewer = make_person(db_session, name="V")
    make_grant(db_session, other_journal, viewer)
    actor = make_steward(db_session)

    impact = people_service.removal_impact(
        db_session, person_id=viewer.id, actor_person_id=actor.id
    )

    assert impact.writes_journal_id is None
    assert impact.writes_journal_title is None
    assert impact.entry_count == 0
    assert impact.reader_count == 0
    assert impact.reads_count == 1
    assert impact.blocked is None


# --- route-level chokepoints -----------------------------------------------------------------


def test_removed_person_session_is_rejected(client: TestClient, app_db: Session) -> None:
    steward = steward_client(client)
    grandma = make_person(app_db, name="Grandma")
    make_journal(app_db, grandma)
    _, raw = make_link(app_db, grandma)
    assert client.post(_CLAIM, json={"token": raw}).status_code == 200
    assert client.get(_ME).status_code == 200

    people_service.remove_person(app_db, person_id=grandma.id, actor_person_id=steward["id"])

    assert client.get(_ME).status_code == 401


def test_removed_steward_cannot_log_in(client: TestClient, app_db: Session) -> None:
    steward = steward_client(client, name="Sam", password=STEWARD_PASSWORD)
    second_steward = make_steward(app_db, name="Backup")

    people_service.remove_person(app_db, person_id=steward["id"], actor_person_id=second_steward.id)

    response = client.post(_LOGIN, json={"display_name": "Sam", "password": STEWARD_PASSWORD})

    assert response.status_code == 401
    assert response.json()["detail"] == "That name and password don't match."


def test_removed_person_cannot_claim_a_link(client: TestClient, app_db: Session) -> None:
    make_person(app_db, name="Sam", steward=True)
    grandma = make_person(app_db, name="Grandma")
    make_journal(app_db, grandma)
    _, raw = make_link(app_db, grandma)
    # Stamped directly, bypassing `remove_person`, so the link deliberately survives —
    # this test is about the `claim` route's own guard, not the link-burning belt-and-braces.
    grandma.removed_at = utcnow()
    app_db.commit()

    response = client.post(_CLAIM, json={"token": raw})

    assert response.status_code == 400
    assert set(response.json()) == {"steward_name"}
    assert get_settings().session_cookie_name not in response.cookies


def test_may_send_refuses_a_removed_person(db_session: Session) -> None:
    person = make_person(db_session, name="P")
    person.email = "sam@example.com"
    person.removed_at = utcnow()
    db_session.commit()

    for kind in ("nudge", "digest", "answered", "asked", "link"):
        assert may_send(person, kind) is False


def test_may_send_fails_closed_for_removed_person_with_unrecognized_kind(
    db_session: Session,
) -> None:
    """Contrasts with `test_mail_prefs.py::test_may_send_fails_open_for_an_unrecognized_kind`:
    an unknown kind is normally treated as untoggleable and always sendable, because it has no
    entry in `TOGGLE_BY_KIND`. The removed-person short-circuit runs *before* that lookup, so
    it must still apply even to a kind `may_send` has never heard of."""
    person = make_person(db_session, name="P")
    person.email = "sam@example.com"
    person.removed_at = utcnow()
    db_session.commit()

    assert may_send(person, "totally-not-a-kind") is False


def test_resolve_current_person_rejects_removed_person_even_with_a_live_session(
    client: TestClient, app_db: Session
) -> None:
    """Isolates the `removed_at` check in `auth/deps.py::resolve_current_person` from the
    session-revocation belt-and-braces: stamps `removed_at` directly, bypassing
    `remove_person` entirely (which would also revoke the device session), so the device
    session itself stays live. Only the `removed_at` check can be responsible for the 401
    that follows."""
    make_person(app_db, name="Sam", steward=True)
    grandma = make_person(app_db, name="Grandma")
    make_journal(app_db, grandma)
    _, raw = make_link(app_db, grandma)
    assert client.post(_CLAIM, json={"token": raw}).status_code == 200
    assert client.get(_ME).status_code == 200

    grandma.removed_at = utcnow()
    app_db.commit()

    response = client.get(_ME)

    assert response.status_code == 401


def test_removed_steward_who_writes_fails_all_three_auth_chokepoints(
    client: TestClient, app_db: Session
) -> None:
    """A single removed person exercising all three independent stop points at once: a
    Steward who also writes a journal, holding both an established cookie session and an
    unused claim link at the moment they are removed. `resolve_current_person`, `login`'s
    query filter, and `claim`'s explicit guard must each fail closed on their own — this
    would catch a regression that only fixed one of the three chokepoints."""
    steward = steward_client(client, name="Sam", password=STEWARD_PASSWORD)
    second_steward = make_steward(app_db, name="Backup")
    people_service.give_journal(app_db, person_id=steward["id"])
    steward_person = app_db.get(Person, steward["id"])
    assert steward_person is not None
    _, raw_claim = make_link(app_db, steward_person, purpose=LinkPurpose.claim)

    assert client.get(_ME).status_code == 200  # sanity: session live before removal

    people_service.remove_person(
        app_db, person_id=steward["id"], actor_person_id=second_steward.id
    )

    # 1. The cookie session already on `client`.
    assert client.get(_ME).status_code == 401
    # 2. A fresh password login.
    login_response = client.post(
        _LOGIN, json={"display_name": "Sam", "password": STEWARD_PASSWORD}
    )
    assert login_response.status_code == 401
    # 3. The claim link — burned by `remove_person` itself, so this also confirms that
    #    belt-and-braces step ran; `test_removed_person_cannot_claim_a_link` isolates the
    #    route's own `removed_at` guard for a link that survives instead.
    claim_response = client.post(_CLAIM, json={"token": raw_claim})
    assert claim_response.status_code == 400
