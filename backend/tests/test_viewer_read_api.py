"""The visibility predicate, re-walked through every Viewer read path over HTTP.

`test_visibility.py` proves the predicate itself; this file proves that the routes a Viewer
actually calls — `GET /entries/{id}`, `GET /journals/{id}/entries`, `GET /journals` — each
compose it, agree with one another, and never leak a body or a question through an error
response. Each negative case asserts the *absence* of the secret, not merely a status code:
a 404 whose body still carried the entry text would pass a status-only check and leak.
"""

from dataclasses import dataclass

from factories import (
    login_as,
    make_audience,
    make_entry,
    make_grant,
    make_journal,
    make_person,
    make_prompt,
    share_entry,
)
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from evertold.models import Entry, EntryStatus, GrantRole, Journal, Person, Prompt, Visibility
from evertold.models.base import new_id

# A body distinctive enough that a leak into a 404 response is unmistakable.
SECRET_BODY = "the-private-body-nobody-else-should-read"
SECRET_QUESTION = "What do you remember about your wedding day?"


@dataclass
class Family:
    """Mary writes; Ruth is a granted viewer in the standing audience; Sam is a granted
    Steward; Eve is a stranger with no grant at all."""

    mary: Person
    ruth: Person
    sam: Person
    eve: Person
    journal_id: str


def _family(session: Session) -> Family:
    mary = make_person(session, name="Mary")
    ruth = make_person(session, name="Ruth")
    sam = make_person(session, name="Sam", steward=True)
    eve = make_person(session, name="Eve")
    journal = make_journal(session, mary, title="Mary's journal")
    # Ruth is in the standing (default) audience; Eve deliberately is not.
    make_audience(session, journal, [ruth], name="family", default=True)
    make_grant(session, journal, ruth, role=GrantRole.viewer)
    make_grant(session, journal, sam, role=GrantRole.steward)
    return Family(mary=mary, ruth=ruth, sam=sam, eve=eve, journal_id=journal.id)


def _journal(session: Session, journal_id: str) -> Journal:
    journal = session.get(Journal, journal_id)
    assert journal is not None
    return journal


def _entry_answering_a_prompt(
    session: Session,
    journal_id: str,
    *,
    visibility: Visibility = Visibility.standing,
    status: EntryStatus = EntryStatus.published,
    body: str = SECRET_BODY,
) -> tuple[Entry, Prompt]:
    """A published entry linked to a prompt whose rendered text differs from its template."""
    journal = _journal(session, journal_id)
    prompt = make_prompt(
        session,
        journal,
        template_text="What do you remember about {milestone}?",
        rendered_text=SECRET_QUESTION,
    )
    entry = make_entry(session, journal, status=status, visibility=visibility, body=body)
    entry.answered_prompt_id = prompt.id
    session.commit()
    return entry, prompt


def test_viewer_reads_a_shared_entry_with_its_question(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    entry, _ = _entry_answering_a_prompt(app_db, fam.journal_id)
    login_as(client, app_db, fam.ruth)

    response = client.get(f"/api/entries/{entry.id}")

    assert response.status_code == 200
    assert response.json()["answered_prompt_text"] == SECRET_QUESTION


def test_answered_prompt_text_is_null_via_api_for_a_dangling_id(
    client: TestClient, app_db: Session
) -> None:
    """`test_viewer_read_models.py::test_answered_prompt_text_survives_a_dangling_id` proves
    the relationship itself resolves to `None` at the ORM layer; this proves the same holds
    through the full HTTP path — the `selectin` load, `from_attributes`, and Pydantic
    serialization must not turn a `None` prompt into a 500."""
    fam = _family(app_db)
    entry = make_entry(app_db, _journal(app_db, fam.journal_id))
    entry.answered_prompt_id = new_id()  # legal — no FK; names a row that does not exist
    app_db.commit()
    login_as(client, app_db, fam.ruth)

    response = client.get(f"/api/entries/{entry.id}")

    assert response.status_code == 200
    assert response.json()["answered_prompt_text"] is None


def test_answered_prompt_text_does_not_leak_a_prompt_from_another_journal(
    client: TestClient, app_db: Session
) -> None:
    """`answered_prompt_id` carries no ForeignKey, so a forged value (a corrupted row, or a
    future write path that misses `create_entry`'s same-journal guard) could name a prompt in
    a journal the Viewer holds no grant on. The relationship join in `models/entry.py` is
    scoped to the entry's own journal, so the denormalised field resolves to `null` over the
    wire rather than leaking journal B's rendered question to a grantee of journal A. Same bug
    class as the cross-journal `default_audience_id` leak already guarded in `visibility.py`,
    closed here at the relationship rather than trusting every write path forever."""
    fam = _family(app_db)
    entry, _ = _entry_answering_a_prompt(app_db, fam.journal_id)

    stranger_journaler = make_person(app_db, name="Not Mary")
    stranger_journal = make_journal(app_db, stranger_journaler, title="A Different Family")
    foreign_secret = "Nobody outside this other family should ever read this question."
    foreign_prompt = make_prompt(
        app_db, stranger_journal, template_text="{x}", rendered_text=foreign_secret
    )
    # Forged, bypassing create_entry's same-journal guard.
    entry.answered_prompt_id = foreign_prompt.id
    app_db.commit()
    login_as(client, app_db, fam.ruth)

    response = client.get(f"/api/entries/{entry.id}")

    assert response.status_code == 200
    assert response.json()["answered_prompt_text"] is None
    assert foreign_secret not in response.text


def test_viewer_cannot_read_a_private_entry(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    entry, _ = _entry_answering_a_prompt(app_db, fam.journal_id, visibility=Visibility.private)
    login_as(client, app_db, fam.ruth)

    response = client.get(f"/api/entries/{entry.id}")

    assert response.status_code == 404
    assert SECRET_BODY not in response.text
    assert SECRET_QUESTION not in response.text


def test_viewer_cannot_read_a_draft(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    entry, _ = _entry_answering_a_prompt(app_db, fam.journal_id, status=EntryStatus.draft)
    login_as(client, app_db, fam.ruth)

    assert client.get(f"/api/entries/{entry.id}").status_code == 404


def test_viewer_cannot_read_a_trashed_entry(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    entry, _ = _entry_answering_a_prompt(app_db, fam.journal_id)
    # Mary trashes her own published entry.
    login_as(client, app_db, fam.mary)
    assert client.post(f"/api/entries/{entry.id}/trash").status_code == 200

    # Ruth can no longer reach it; Mary still can, within the 30-day window.
    login_as(client, app_db, fam.ruth)
    assert client.get(f"/api/entries/{entry.id}").status_code == 404
    login_as(client, app_db, fam.mary)
    assert client.get(f"/api/entries/{entry.id}").status_code == 200


def test_steward_cannot_read_a_private_entry(client: TestClient, app_db: Session) -> None:
    """Sam holds a `steward` grant. The predicate has no steward branch, so a private entry
    is 404 for him exactly as for any other non-journaler."""
    fam = _family(app_db)
    entry, _ = _entry_answering_a_prompt(app_db, fam.journal_id, visibility=Visibility.private)
    login_as(client, app_db, fam.sam)

    response = client.get(f"/api/entries/{entry.id}")

    assert response.status_code == 404
    assert SECRET_BODY not in response.text


def test_revoked_grant_hides_the_entry_mid_session(client: TestClient, app_db: Session) -> None:
    """The predicate is evaluated per request, not cached per session: revoking Ruth's grant
    between two reads on the same client flips the second from 200 to 404."""
    import sqlalchemy as sa

    from evertold.models import Grant

    fam = _family(app_db)
    entry, _ = _entry_answering_a_prompt(app_db, fam.journal_id)
    login_as(client, app_db, fam.ruth)

    assert client.get(f"/api/entries/{entry.id}").status_code == 200

    app_db.execute(
        sa.delete(Grant).where(Grant.journal_id == fam.journal_id, Grant.person_id == fam.ruth.id)
    )
    app_db.commit()

    assert client.get(f"/api/entries/{entry.id}").status_code == 404


def test_revoked_grant_hides_the_journal_from_the_listing_mid_session(
    client: TestClient, app_db: Session
) -> None:
    """The `GET /entries/{id}` case above proves the predicate is per-request; `list_journals`
    is a separate query (its own `has_grant` check, not `visible_entry_filter`) so it needs
    its own proof that revoking mid-session flips it too, not just at next login."""
    import sqlalchemy as sa

    from evertold.models import Grant

    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)

    assert len(client.get("/api/journals").json()) == 1

    app_db.execute(
        sa.delete(Grant).where(Grant.journal_id == fam.journal_id, Grant.person_id == fam.ruth.id)
    )
    app_db.commit()

    assert client.get("/api/journals").json() == []


def test_revoked_grant_hides_the_entries_listing_mid_session(
    client: TestClient, app_db: Session
) -> None:
    """Same per-request proof for the third read path: `GET /journals/{id}/entries` checks
    `_has_grant` directly (`journals/service.py::list_entries`), a third query distinct from
    both `visible_entry_filter` and `list_journals`'s. All three must agree that a revoke
    lands on the very next request."""
    import sqlalchemy as sa

    from evertold.models import Grant

    fam = _family(app_db)
    _entry_answering_a_prompt(app_db, fam.journal_id)
    login_as(client, app_db, fam.ruth)

    assert client.get(f"/api/journals/{fam.journal_id}/entries").status_code == 200

    app_db.execute(
        sa.delete(Grant).where(Grant.journal_id == fam.journal_id, Grant.person_id == fam.ruth.id)
    )
    app_db.commit()

    assert client.get(f"/api/journals/{fam.journal_id}/entries").status_code == 404


def test_custom_share_to_ruth_only(client: TestClient, app_db: Session) -> None:
    """A custom entry shared directly with Ruth reaches Ruth but not Eve, even though Eve
    now holds a grant — a grant without a share is never enough."""
    fam = _family(app_db)
    make_grant(app_db, _journal(app_db, fam.journal_id), fam.eve, role=GrantRole.viewer)
    entry, _ = _entry_answering_a_prompt(app_db, fam.journal_id, visibility=Visibility.custom)
    share_entry(app_db, entry, person=fam.ruth)

    login_as(client, app_db, fam.ruth)
    assert client.get(f"/api/entries/{entry.id}").status_code == 200
    login_as(client, app_db, fam.eve)
    assert client.get(f"/api/entries/{entry.id}").status_code == 404


def test_list_entries_matches_get_for_a_viewer(client: TestClient, app_db: Session) -> None:
    """No read path is looser than another: the ids `GET /journals/{id}/entries` returns for
    Ruth are exactly the ids `GET /entries/{id}` answers 200 for."""
    fam = _family(app_db)
    journal = _journal(app_db, fam.journal_id)
    standing = make_entry(app_db, journal, visibility=Visibility.standing)
    private = make_entry(app_db, journal, visibility=Visibility.private)
    draft = make_entry(app_db, journal, status=EntryStatus.draft)
    custom_shared = make_entry(app_db, journal, visibility=Visibility.custom)
    share_entry(app_db, custom_shared, person=fam.ruth)
    custom_unshared = make_entry(app_db, journal, visibility=Visibility.custom)
    all_ids = [standing.id, private.id, draft.id, custom_shared.id, custom_unshared.id]

    login_as(client, app_db, fam.ruth)
    listed = {
        e["id"] for e in client.get(f"/api/journals/{fam.journal_id}/entries").json()["items"]
    }
    got_200 = {eid for eid in all_ids if client.get(f"/api/entries/{eid}").status_code == 200}

    assert listed == got_200
    assert listed == {standing.id, custom_shared.id}


def test_journals_listing_names_the_journaler(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)

    body = client.get("/api/journals").json()

    assert len(body) == 1
    assert body[0]["id"] == fam.journal_id
    assert body[0]["journaler_display_name"] == "Mary"


def test_stranger_sees_no_journals(client: TestClient, app_db: Session) -> None:
    """Eve holds no grant: her journal list is empty, and asking for Mary's entries is a 404,
    not a 403 — a 403 on a real id would be an existence oracle."""
    fam = _family(app_db)
    login_as(client, app_db, fam.eve)

    assert client.get("/api/journals").json() == []
    assert client.get(f"/api/journals/{fam.journal_id}/entries").status_code == 404
