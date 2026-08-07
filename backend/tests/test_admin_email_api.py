"""The Steward's email surface: `/api/admin/people/{id}/links/send`, `/api/admin/email/*`,
and `/api/admin/people/{id}/contact`.

Uses the same `client` + `app_db` pattern as `test_admin_api.py`; `mail_queue` is called
directly (rather than through the not-yet-existent cadence/worker jobs) to seed rows in
specific states — pending, dead, sent — the way `test_mail_queue.py` itself does.
"""

from datetime import timedelta
from pathlib import Path

import pytest
from factories import login_as, make_grant, make_journal, make_person, steward_client
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from evertold.auth.links import links_for
from evertold.config import get_settings
from evertold.mail import queue as mail_queue
from evertold.models import EmailJob, EmailJobStatus, GrantRole, Journal, LinkToken, Person
from evertold.models.base import utcnow

_PEOPLE = "/api/admin/people"
_EMAIL_JOBS = "/api/admin/email/jobs"
_EMAIL_STATUS = "/api/admin/email/status"


def _send_path(person_id: str) -> str:
    return f"{_PEOPLE}/{person_id}/links/send"


def _contact_path(person_id: str) -> str:
    return f"{_PEOPLE}/{person_id}/contact"


def _make_pending_job(session: Session, person: Person, *, kind: str = "nudge") -> EmailJob:
    job = mail_queue.enqueue(session, person_id=person.id, kind=kind, payload={})
    assert job is not None
    return job


def _make_dead_job(
    session: Session, monkeypatch: pytest.MonkeyPatch, person: Person, *, kind: str = "nudge"
) -> EmailJob:
    monkeypatch.setenv("EVERTOLD_EMAIL_MAX_ATTEMPTS", "1")
    get_settings.cache_clear()
    job = _make_pending_job(session, person, kind=kind)
    claimed = mail_queue.claim(session, job.id)
    assert claimed is not None
    mail_queue.mark_failed(session, claimed, error="boom", now=utcnow())
    session.refresh(job)
    assert job.status == EmailJobStatus.dead
    return job


def _make_sent_job(session: Session, person: Person, *, kind: str = "nudge") -> EmailJob:
    job = _make_pending_job(session, person, kind=kind)
    claimed = mail_queue.claim(session, job.id)
    assert claimed is not None
    mail_queue.mark_sent(session, claimed, now=utcnow())
    session.refresh(job)
    return job


# --- send a link by email ---------------------------------------------------------------


def test_send_link_queues_a_job(mailbox: Path, client: TestClient, app_db: Session) -> None:
    steward_client(client)
    viewer = make_person(app_db, name="Uncle Ray")
    viewer.email = "ray@example.com"
    app_db.commit()

    response = client.post(_send_path(viewer.id), json={"purpose": "claim"})

    assert response.status_code == 202
    body = response.json()
    assert body["queued"] is True
    assert body["to"] == "ray@example.com"
    jobs = app_db.execute(select(EmailJob)).scalars().all()
    assert len(jobs) == 1
    assert jobs[0].kind == "link"


def test_send_link_mints_a_fresh_link_each_time(
    mailbox: Path, client: TestClient, app_db: Session
) -> None:
    steward_client(client)
    person = make_person(app_db, name="Uncle Ray")
    person.email = "ray@example.com"
    app_db.commit()

    first = client.post(_send_path(person.id), json={"purpose": "claim"})
    second = client.post(_send_path(person.id), json={"purpose": "claim"})

    assert first.status_code == 202
    assert second.status_code == 202
    app_db.expire_all()
    tokens = links_for(app_db, person.id)
    assert len(tokens) == 2
    assert tokens[0].id != tokens[1].id
    # Newest first: the second send's token is still live, the first's was invalidated.
    assert tokens[0].used_at is None
    assert tokens[1].used_at is not None


def test_send_link_never_returns_the_url(
    mailbox: Path, client: TestClient, app_db: Session
) -> None:
    steward_client(client)
    person = make_person(app_db, name="Uncle Ray")
    person.email = "ray@example.com"
    app_db.commit()

    response = client.post(_send_path(person.id), json={"purpose": "claim"})

    assert response.status_code == 202
    assert "/join#" not in response.text


def test_send_link_refuses_without_an_address(
    mailbox: Path, client: TestClient, app_db: Session
) -> None:
    steward_client(client)
    person = make_person(app_db, name="Uncle Ray")

    response = client.post(_send_path(person.id), json={"purpose": "claim"})

    assert response.status_code == 409
    assert "Uncle Ray" in response.json()["detail"]


def test_send_link_refuses_without_a_transport(client: TestClient, app_db: Session) -> None:
    """No `mailbox` fixture here: the autouse `_disable_email_worker` fixture leaves mail off,
    the same "no transport configured" state a family running with no SMTP set up would see."""
    steward_client(client)
    person = make_person(app_db, name="Uncle Ray")
    person.email = "ray@example.com"
    app_db.commit()

    response = client.post(_send_path(person.id), json={"purpose": "claim"})

    assert response.status_code == 503
    assert app_db.execute(select(EmailJob)).scalars().all() == []
    # The precondition checks run before minting: a 503 must not burn the person's existing
    # link for nothing.
    assert app_db.execute(select(LinkToken)).scalars().all() == []


def test_send_link_requires_a_steward(client: TestClient, app_db: Session) -> None:
    journaler = make_person(app_db, name="Grandma")
    make_journal(app_db, journaler)
    login_as(client, app_db, journaler)

    response = client.post(_send_path(journaler.id), json={"purpose": "claim"})

    assert response.status_code == 403


def test_send_link_uses_the_journaler_name_for_an_invite(
    mailbox: Path, client: TestClient, app_db: Session
) -> None:
    steward_client(client)
    mary = make_person(app_db, name="Mary")
    journal = make_journal(app_db, mary)
    viewer = make_person(app_db, name="Uncle Ray")
    viewer.email = "ray@example.com"
    app_db.commit()
    make_grant(app_db, journal, viewer, role=GrantRole.viewer)

    response = client.post(_send_path(viewer.id), json={"purpose": "invite"})

    assert response.status_code == 202
    job = app_db.execute(select(EmailJob)).scalars().one()
    assert job.payload["journaler"] == "Mary"


def test_send_link_falls_back_when_there_is_no_grant(
    mailbox: Path, client: TestClient, app_db: Session
) -> None:
    steward_client(client)
    viewer = make_person(app_db, name="Uncle Ray")
    viewer.email = "ray@example.com"
    app_db.commit()

    response = client.post(_send_path(viewer.id), json={"purpose": "invite"})

    assert response.status_code == 202
    job = app_db.execute(select(EmailJob)).scalars().one()
    assert job.payload["journaler"] == "Uncle Ray"


# --- email health ------------------------------------------------------------------------


def test_email_jobs_lists_newest_first(
    mailbox: Path, client: TestClient, app_db: Session
) -> None:
    steward_client(client)
    person = make_person(app_db, name="Grandma")
    jobs = [_make_pending_job(app_db, person) for _ in range(3)]
    now = utcnow()
    for offset, job in enumerate(jobs):
        job.updated_at = now + timedelta(seconds=offset)
    app_db.commit()

    response = client.get(_EMAIL_JOBS)

    assert response.status_code == 200
    body = response.json()
    assert [row["id"] for row in body] == [jobs[2].id, jobs[1].id, jobs[0].id]
    assert all(row["person_display_name"] == "Grandma" for row in body)


def test_email_jobs_filters_dead(
    mailbox: Path, client: TestClient, app_db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    steward_client(client)
    person = make_person(app_db, name="Grandma")
    dead = _make_dead_job(app_db, monkeypatch, person)
    _make_pending_job(app_db, person, kind="digest")

    response = client.get(_EMAIL_JOBS, params={"status_filter": "dead"})

    assert response.status_code == 200
    body = response.json()
    assert len(body) == 1
    assert body[0]["id"] == dead.id


def test_email_jobs_never_expose_the_payload(
    mailbox: Path, client: TestClient, app_db: Session
) -> None:
    steward_client(client)
    person = make_person(app_db, name="Uncle Ray")
    person.email = "ray@example.com"
    app_db.commit()
    sent = client.post(_send_path(person.id), json={"purpose": "claim"})
    assert sent.status_code == 202

    response = client.get(_EMAIL_JOBS)

    assert response.status_code == 200
    body = response.json()
    assert all("payload" not in row for row in body)
    assert "/join#" not in response.text


def test_retry_revives_a_dead_job(
    mailbox: Path, client: TestClient, app_db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    steward_client(client)
    person = make_person(app_db, name="Grandma")
    dead = _make_dead_job(app_db, monkeypatch, person)

    response = client.post(f"{_EMAIL_JOBS}/{dead.id}/retry")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "pending"
    assert body["attempts"] == 0
    assert body["error"] is None


def test_retry_rejects_a_pending_job(mailbox: Path, client: TestClient, app_db: Session) -> None:
    steward_client(client)
    person = make_person(app_db, name="Grandma")
    job = _make_pending_job(app_db, person)

    response = client.post(f"{_EMAIL_JOBS}/{job.id}/retry")

    assert response.status_code == 404
    app_db.expire_all()
    fresh = app_db.get(EmailJob, job.id)
    assert fresh is not None
    assert fresh.status == EmailJobStatus.pending
    assert fresh.attempts == 0


def test_email_status_reports_not_configured(client: TestClient, app_db: Session) -> None:
    steward_client(client)

    response = client.get(_EMAIL_STATUS)

    assert response.status_code == 200
    body = response.json()
    assert body["configured"] is False
    assert body["pending"] == 0
    assert body["dead"] == 0
    assert body["sent_last_7_days"] == 0


def test_email_status_counts_by_state(
    mailbox: Path, client: TestClient, app_db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    steward_client(client)
    person = make_person(app_db, name="Grandma")
    _make_pending_job(app_db, person, kind="nudge")
    _make_pending_job(app_db, person, kind="digest")
    _make_dead_job(app_db, monkeypatch, person, kind="answered")
    _make_sent_job(app_db, person, kind="nudge")

    response = client.get(_EMAIL_STATUS)

    assert response.status_code == 200
    body = response.json()
    assert body["configured"] is True
    assert body["pending"] == 2
    assert body["dead"] == 1
    assert body["sent_last_7_days"] == 1


# --- contact and toggles -------------------------------------------------------------------


def test_patch_contact_sets_an_address(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    journaler = make_person(app_db, name="Grandma")
    make_journal(app_db, journaler)

    response = client.patch(_contact_path(journaler.id), json={"email": "grandma@example.com"})

    assert response.status_code == 200
    body = response.json()
    assert body["email"] == "grandma@example.com"
    assert body["nudge"] is True
    assert body["digest"] is True
    assert body["answered"] is True


def test_patch_contact_is_set_only(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    journaler = make_person(app_db, name="Grandma")
    make_journal(app_db, journaler)
    journaler.email = "grandma@example.com"
    app_db.commit()

    response = client.patch(_contact_path(journaler.id), json={"nudge": False})

    assert response.status_code == 200
    body = response.json()
    assert body["nudge"] is False
    assert body["email"] == "grandma@example.com"


def test_patch_contact_clears_an_address(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    journaler = make_person(app_db, name="Grandma")
    make_journal(app_db, journaler)
    journaler.email = "grandma@example.com"
    app_db.commit()

    response = client.patch(_contact_path(journaler.id), json={"email": None})

    assert response.status_code == 200
    assert response.json()["email"] is None


def test_patch_contact_rejects_a_bad_address(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    journaler = make_person(app_db, name="Grandma")
    make_journal(app_db, journaler)

    response = client.patch(_contact_path(journaler.id), json={"email": "not an address"})

    assert response.status_code == 422


def test_patch_contact_requires_a_steward(client: TestClient, app_db: Session) -> None:
    journaler = make_person(app_db, name="Grandma")
    make_journal(app_db, journaler)
    login_as(client, app_db, journaler)

    response = client.patch(_contact_path(journaler.id), json={"nudge": False})

    assert response.status_code == 403


def test_admin_person_out_carries_the_toggles(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    make_person(app_db, name="Grandma")

    response = client.get(_PEOPLE)

    assert response.status_code == 200
    for row in response.json():
        assert "nudge" in row
        assert "digest" in row
        assert "answered" in row


# --- risk area 4: AdminContactPatch empty-object is a true no-op --------------------------


def test_patch_contact_with_empty_body_is_a_no_op(client: TestClient, app_db: Session) -> None:
    """`model_fields_set` is empty for `{}`, so `changed` never flips to True and `db.commit()`
    is never reached. Only implied by the route's `if changed:` guard until now — nothing
    pinned that an empty PATCH leaves every column, including `updated_at`-style side effects,
    untouched."""
    steward_client(client)
    journaler = make_person(app_db, name="Grandma")
    make_journal(app_db, journaler)
    journaler.email = "grandma@example.com"
    journaler.notify_digest = False
    app_db.commit()

    response = client.patch(_contact_path(journaler.id), json={})

    assert response.status_code == 200
    body = response.json()
    assert body["email"] == "grandma@example.com"
    assert body["nudge"] is True
    assert body["digest"] is False
    assert body["answered"] is True
    app_db.expire_all()
    fresh = app_db.get(Person, journaler.id)
    assert fresh is not None
    assert fresh.email == "grandma@example.com"
    assert fresh.notify_digest is False


# --- risk area 5: no-email AND no-transport, simultaneously -------------------------------


def test_send_link_with_no_address_and_no_transport_reports_the_address_first(
    client: TestClient, app_db: Session
) -> None:
    """No `mailbox` fixture: the autouse `_disable_email_worker` fixture leaves transport
    unconfigured, same as `test_send_link_refuses_without_a_transport`. Combined with a person
    who also has no email, the route's docstring promises the 409 (no address) wins over the
    503 (no transport) — that ordering was only ever exercised for each cause alone."""
    steward_client(client)
    person = make_person(app_db, name="Uncle Ray")

    response = client.post(_send_path(person.id), json={"purpose": "claim"})

    assert response.status_code == 409
    assert "Uncle Ray" in response.json()["detail"]
    assert app_db.execute(select(EmailJob)).scalars().all() == []
    assert app_db.execute(select(LinkToken)).scalars().all() == []


# --- risk area 1: _journaler_display_name_for_link's untested branches --------------------


def test_send_link_invite_uses_the_first_grant_when_a_viewer_holds_several(
    mailbox: Path, client: TestClient, app_db: Session
) -> None:
    """Only a single-grant Viewer was ever exercised. `_journaler_display_name_for_link` runs
    `db.query(Grant).filter(...).first()` with no `order_by`, so which journal "wins" for a
    Viewer granted on more than one is undefined by SQL and only pinned by this test's
    observed behaviour (first-inserted-first-returned, on this ORM/SQLite combination)."""
    steward_client(client)
    aaron = make_person(app_db, name="Aaron")
    journal_a = make_journal(app_db, aaron, title="Aaron's journal")
    beth = make_person(app_db, name="Beth")
    journal_b = make_journal(app_db, beth, title="Beth's journal")
    viewer = make_person(app_db, name="Uncle Ray")
    viewer.email = "ray@example.com"
    app_db.commit()
    make_grant(app_db, journal_a, viewer, role=GrantRole.viewer)
    make_grant(app_db, journal_b, viewer, role=GrantRole.viewer)

    response = client.post(_send_path(viewer.id), json={"purpose": "invite"})

    assert response.status_code == 202
    job = app_db.execute(select(EmailJob)).scalars().one()
    assert job.payload["journaler"] == "Aaron"


def test_send_link_invite_falls_back_when_the_granted_journal_row_is_gone(
    mailbox: Path, client: TestClient, app_db: Session
) -> None:
    """The no-hard-delete invariant means a Grant should never dangle in production, but
    `_journaler_display_name_for_link` guards it anyway: `db.get(Journal, ...)` returning
    `None` falls back to the person's own name, the same behaviour as the no-grant-yet case,
    rather than raising. Bypass the FK constraint for one delete to exercise the branch, the
    same pattern `test_admin_prompts.py` uses for a dangling `Prompt.journal_id`."""
    steward_client(client)
    mary = make_person(app_db, name="Mary")
    journal = make_journal(app_db, mary)
    viewer = make_person(app_db, name="Uncle Ray")
    viewer.email = "ray@example.com"
    app_db.commit()
    make_grant(app_db, journal, viewer, role=GrantRole.viewer)

    app_db.execute(text("PRAGMA foreign_keys=OFF"))
    app_db.query(Journal).filter(Journal.id == journal.id).delete()
    app_db.commit()
    app_db.execute(text("PRAGMA foreign_keys=ON"))
    app_db.commit()

    response = client.post(_send_path(viewer.id), json={"purpose": "invite"})

    assert response.status_code == 202
    job = app_db.execute(select(EmailJob)).scalars().one()
    assert job.payload["journaler"] == "Uncle Ray"


# --- risk area 2: EmailJobOut when the referenced person is gone --------------------------


def test_email_jobs_falls_back_to_someone_when_the_person_row_is_gone(
    mailbox: Path, client: TestClient, app_db: Session
) -> None:
    """`_email_job_out` does `db.get(Person, job.person_id)` and explicitly guards a `None`
    result with `"Someone"` / `to=None` — a defensive branch never exercised until now. A
    `Person` cannot normally vanish out from under an `EmailJob` (real FK, no hard deletes),
    so bypass the constraint the same way the journal-row test above does."""
    steward_client(client)
    person = make_person(app_db, name="Grandma")
    job = _make_pending_job(app_db, person)

    app_db.execute(text("PRAGMA foreign_keys=OFF"))
    app_db.query(Person).filter(Person.id == person.id).delete()
    app_db.commit()
    app_db.execute(text("PRAGMA foreign_keys=ON"))
    app_db.commit()

    response = client.get(_EMAIL_JOBS)

    assert response.status_code == 200
    body = response.json()
    assert len(body) == 1
    assert body[0]["id"] == job.id
    assert body[0]["person_display_name"] == "Someone"
    assert body[0]["to"] is None
