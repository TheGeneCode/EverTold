"""The 403/404/409/400 matrix.

One rule governs the whole table: what you cannot *see* is 404 (never 403, which would
confirm it exists), what you can see but cannot *write* is 403, what is blocked by the
entry's state is 409, and a share naming an impossible target is 400.
"""

from dataclasses import dataclass

import pytest
from factories import (
    login_as,
    make_audience,
    make_entry,
    make_grant,
    make_journal,
    make_person,
)
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from evertold.models import (
    AudienceMember,
    Entry,
    EntryStatus,
    GrantRole,
    Journal,
    Person,
    Visibility,
)
from evertold.sync.revision import soft_delete


@dataclass
class Cast:
    journaler: Person
    member: Person
    steward: Person
    stranger: Person
    journal: Journal
    entry: Entry  # published, standing — visible to `member`
    private: Entry  # published, private — journaler only
    trashed: Entry  # published, standing, tombstoned


@pytest.fixture
def cast(client: TestClient, app_db: Session) -> Cast:
    journaler = make_person(app_db, name="journaler")
    member = make_person(app_db, name="member")
    steward = make_person(app_db, name="steward", steward=True)
    stranger = make_person(app_db, name="stranger")

    journal = make_journal(app_db, journaler)
    make_audience(app_db, journal, [member], name="family", default=True)
    make_grant(app_db, journal, member)
    # A Steward with a steward-role grant, deliberately NOT in the default audience.
    make_grant(app_db, journal, steward, role=GrantRole.steward)

    entry = make_entry(app_db, journal, status=EntryStatus.published)
    private = make_entry(
        app_db, journal, status=EntryStatus.published, visibility=Visibility.private
    )
    trashed = make_entry(app_db, journal, status=EntryStatus.published)
    soft_delete(trashed)
    app_db.commit()

    return Cast(
        journaler=journaler,
        member=member,
        steward=steward,
        stranger=stranger,
        journal=journal,
        entry=entry,
        private=private,
        trashed=trashed,
    )


def _routes(journal_id: str, entry_id: str) -> list[tuple[str, str, dict | None]]:
    return [
        ("get", "/api/journals", None),
        ("post", f"/api/journals/{journal_id}/entries", {"body": "x"}),
        ("get", f"/api/journals/{journal_id}/entries", None),
        ("get", f"/api/entries/{entry_id}", None),
        ("patch", f"/api/entries/{entry_id}", {"body": "x"}),
        ("post", f"/api/entries/{entry_id}/publish", None),
        ("put", f"/api/entries/{entry_id}/visibility", {"visibility": "standing"}),
        ("post", f"/api/entries/{entry_id}/trash", None),
        ("post", f"/api/entries/{entry_id}/restore", None),
    ]


def test_unauth_all_endpoints_401(client: TestClient, cast: Cast) -> None:
    client.cookies.clear()

    for method, path, body in _routes(cast.journal.id, cast.entry.id):
        response = client.request(method, path, json=body)
        assert response.status_code == 401, f"{method.upper()} {path}"


def test_create_in_others_journal_403(client: TestClient, app_db: Session, cast: Cast) -> None:
    login_as(client, app_db, cast.member)

    response = client.post(f"/api/journals/{cast.journal.id}/entries", json={"body": "x"})

    assert response.status_code == 403


def test_create_in_unknown_journal_404(client: TestClient, app_db: Session, cast: Cast) -> None:
    login_as(client, app_db, cast.journaler)

    response = client.post("/api/journals/no-such-journal/entries", json={"body": "x"})

    assert response.status_code == 404


def test_edit_as_viewer_403(client: TestClient, app_db: Session, cast: Cast) -> None:
    """The member can see this entry, so they are told the truth: they cannot write it."""
    login_as(client, app_db, cast.member)

    response = client.patch(f"/api/entries/{cast.entry.id}", json={"body": "x"})

    assert response.status_code == 403


@pytest.mark.parametrize("actor_key,entry_key", [("stranger", "entry"), ("member", "private")])
def test_edit_invisible_entry_404(
    client: TestClient, app_db: Session, cast: Cast, actor_key: str, entry_key: str
) -> None:
    """No oracle: an entry you cannot see is missing, not forbidden."""
    login_as(client, app_db, getattr(cast, actor_key))

    response = client.patch(f"/api/entries/{getattr(cast, entry_key).id}", json={"body": "x"})

    assert response.status_code == 404


def test_publish_as_viewer_403(client: TestClient, app_db: Session, cast: Cast) -> None:
    login_as(client, app_db, cast.member)

    assert client.post(f"/api/entries/{cast.entry.id}/publish").status_code == 403


def test_visibility_as_viewer_403(client: TestClient, app_db: Session, cast: Cast) -> None:
    login_as(client, app_db, cast.member)

    response = client.put(
        f"/api/entries/{cast.entry.id}/visibility", json={"visibility": "private"}
    )

    assert response.status_code == 403


@pytest.mark.parametrize("action", ["trash", "restore"])
def test_trash_restore_as_viewer_403(
    client: TestClient, app_db: Session, cast: Cast, action: str
) -> None:
    login_as(client, app_db, cast.member)

    assert client.post(f"/api/entries/{cast.entry.id}/{action}").status_code == 403


def test_steward_cannot_read_private_404(client: TestClient, app_db: Session, cast: Cast) -> None:
    """A Steward administers people and links, never entry content."""
    login_as(client, app_db, cast.steward)

    assert client.get(f"/api/entries/{cast.private.id}").status_code == 404


def test_steward_cannot_write_403_or_404(client: TestClient, app_db: Session, cast: Cast) -> None:
    """A steward-role grant confers no reads, so most entries are simply 404 to them.

    The grant alone does not make entries visible — the Steward is deliberately not in the
    default audience, so even the standing entry is invisible and answers 404. Only once
    they are an ordinary audience member does an entry become visible enough to earn a
    403, which is the distinction the status-code rule turns on.
    """
    login_as(client, app_db, cast.steward)

    assert client.patch(f"/api/entries/{cast.entry.id}", json={"body": "x"}).status_code == 404
    assert client.patch(f"/api/entries/{cast.private.id}", json={"body": "x"}).status_code == 404

    # Put the Steward in the default audience: the standing entry becomes visible, and the
    # answer changes to 403 — but the private one stays 404 forever.
    journal = app_db.get(Journal, cast.journal.id)
    assert journal is not None
    app_db.add(AudienceMember(audience_id=journal.default_audience_id, person_id=cast.steward.id))
    app_db.commit()

    assert client.patch(f"/api/entries/{cast.entry.id}", json={"body": "x"}).status_code == 403
    assert client.patch(f"/api/entries/{cast.private.id}", json={"body": "x"}).status_code == 404


@pytest.mark.parametrize(
    ("method", "suffix", "body"),
    [
        ("patch", "", {"body": "edited"}),
        ("post", "/publish", None),
        ("put", "/visibility", {"visibility": "private"}),
    ],
)
def test_writes_to_trashed_entry_409(
    client: TestClient, app_db: Session, cast: Cast, method: str, suffix: str, body: dict | None
) -> None:
    """Trash is a state, not a permission: restore it first."""
    login_as(client, app_db, cast.journaler)

    response = client.request(method, f"/api/entries/{cast.trashed.id}{suffix}", json=body)

    assert response.status_code == 409


def test_share_target_wrong_journal_400(client: TestClient, app_db: Session, cast: Cast) -> None:
    """An audience from another journal cannot receive this entry (the phase-4 leak class)."""
    other_journaler = make_person(app_db, name="other")
    other_journal = make_journal(app_db, other_journaler, title="Other")
    foreign = make_audience(app_db, other_journal, [cast.member], name="theirs")
    login_as(client, app_db, cast.journaler)

    response = client.put(
        f"/api/entries/{cast.entry.id}/visibility",
        json={"visibility": "custom", "audience_ids": [foreign.id]},
    )

    assert response.status_code == 400


def test_share_target_person_without_grant_400(
    client: TestClient, app_db: Session, cast: Cast
) -> None:
    login_as(client, app_db, cast.journaler)

    response = client.put(
        f"/api/entries/{cast.entry.id}/visibility",
        json={"visibility": "custom", "person_ids": [cast.stranger.id]},
    )

    assert response.status_code == 400


def test_non_custom_with_share_ids_422(client: TestClient, app_db: Session, cast: Cast) -> None:
    """Naming targets without custom visibility is incoherent — rejected by the schema."""
    login_as(client, app_db, cast.journaler)

    response = client.put(
        f"/api/entries/{cast.entry.id}/visibility",
        json={"visibility": "standing", "audience_ids": ["anything"]},
    )

    assert response.status_code == 422


def test_get_trashed_entry_visible_to_journaler_only(
    client: TestClient, app_db: Session, cast: Cast
) -> None:
    login_as(client, app_db, cast.journaler)
    assert client.get(f"/api/entries/{cast.trashed.id}").status_code == 200

    login_as(client, app_db, cast.member)
    assert client.get(f"/api/entries/{cast.trashed.id}").status_code == 404
