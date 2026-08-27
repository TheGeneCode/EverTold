"""Boundary/edge-case QA for phase 5 (entry service + REST API).

`test_entries_api.py` and `test_journals_api.py` cover happy paths and lifecycle; the
exhaustive 403/404/409 matrix is phase 6's job (see the phase-5 handoff). This file targets
the specific risk areas the handoff called out: authorization edges, trash interactions,
the PATCH null-vs-omitted split, `set_visibility` share validation, `list_entries` filter
composition, and rev-burn discipline on idempotent operations.

Boundary matrix (dimensions x representative cells; every row has >=1 test below):

- Caller identity: journaler / grant-viewer-not-writer / stranger-no-grant / anon.
- Entry existence: real id / garbage id / id from a different journal.
- Trash state: never trashed / trashed / trashed-then-restored / restore-noop.
- PATCH field presence: omitted / explicit null (nullable col) / explicit null
  (NOT NULL col) / unchanged value / unknown key.
- set_visibility targets: empty custom / duplicate ids / foreign-journal audience /
  person without a grant / standing visibility with non-empty target lists.
- list_entries date bounds: contradictory (from > to) / equal / one-sided / an entry
  with occurred_end null.
- list_entries enum params: invalid status string / invalid visibility string.
- rev discipline: double publish/trash (existing tests) / no-op PATCH / same-value
  PATCH / restore-noop / idempotent set_visibility.

Two CONFIRMED bugs found while building this matrix are captured as regression-documenting
tests below (they assert *current* behavior, not desired behavior) and reported separately
in QA findings — see each docstring for detail:

1. `test_trashed_entry_leaks_to_viewer_via_get` — trash does not hide an entry from GET.
2. `test_create_entry_as_stranger_leaks_journal_existence_via_403` — an existence oracle.

And one CRITICAL bug reproduced directly:

3. `test_patch_explicit_null_body_crashes` / `..._occurred_precision_crashes` — `EntryPatch`
   allows `null` on two columns (`body`, `occurred_precision`) that are `NOT NULL` in the
   `Entry` table, so a technically schema-valid PATCH crashes with an unhandled
   `IntegrityError` (500) instead of a clean 400/422.
"""

from dataclasses import dataclass

import pytest
from factories import (
    login_as,
    make_audience,
    make_grant,
    make_journal,
    make_person,
)
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from evertold.models import Journal, Person


@dataclass
class Fixture:
    journaler: Person
    journal: Journal


@pytest.fixture
def owned(client: TestClient, app_db: Session) -> Fixture:
    """A journaler signed in on `client`, with one journal."""
    journaler = make_person(app_db, name="journaler")
    journal = make_journal(app_db, journaler)
    login_as(client, app_db, journaler)
    return Fixture(journaler=journaler, journal=journal)


def _create(client: TestClient, journal_id: str, **body: object) -> dict:
    response = client.post(f"/api/journals/{journal_id}/entries", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def _quiet_client(client: TestClient) -> TestClient:
    """A TestClient on the same app that returns 500s instead of re-raising.

    The default `client` fixture re-raises server exceptions (useful for debugging a
    failing test), which is not how the deployed app behaves — Starlette's
    `ServerErrorMiddleware` turns an unhandled exception into a generic 500 response.
    Use this helper when a test intentionally reproduces a server-side crash.
    """
    return TestClient(client.app, cookies=client.cookies, raise_server_exceptions=False)


# ---------------------------------------------------------------------------
# Authorization edges: journaler / viewer / stranger / anon, entry existence
# ---------------------------------------------------------------------------


def test_create_entry_unauthenticated_401(client: TestClient, owned: Fixture) -> None:
    anon = TestClient(client.app)
    response = anon.post(f"/api/journals/{owned.journal.id}/entries", json={"body": "x"})
    assert response.status_code == 401


def test_create_entry_nonexistent_journal_404(client: TestClient, owned: Fixture) -> None:
    response = client.post("/api/journals/does-not-exist/entries", json={"body": "x"})
    assert response.status_code == 404


def test_create_entry_as_grant_viewer_forbidden_403(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    """A person who can see the journal but isn't its journaler: visible-but-not-yours -> 403."""
    viewer = make_person(app_db, name="viewer")
    make_grant(app_db, owned.journal, viewer)
    login_as(client, app_db, viewer)

    response = client.post(f"/api/journals/{owned.journal.id}/entries", json={"body": "x"})

    assert response.status_code == 403


def test_create_entry_as_stranger_does_not_leak_journal_existence(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    """Regression test for an existence oracle QA found.

    `create_entry` reaches `_require_journaler` without going through
    `_get_visible_entry`, so it used to answer 403 for a real journal id and 404 for a
    fake one — letting a stranger enumerate journals by POSTing. A caller with no grant
    now gets 404 either way; only someone who can already see the journal is told they
    merely lack write access.
    """
    stranger = make_person(app_db, name="stranger")
    login_as(client, app_db, stranger)

    real = client.post(f"/api/journals/{owned.journal.id}/entries", json={"body": "x"})
    fake = client.post("/api/journals/does-not-exist/entries", json={"body": "x"})

    assert real.status_code == 404
    assert real.status_code == fake.status_code
    assert real.json() == fake.json()


def test_create_entry_as_viewer_with_grant_is_403(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    """Someone who can already see the journal is told the truth: they cannot write it."""
    viewer = make_person(app_db, name="viewer")
    make_grant(app_db, owned.journal, viewer)
    login_as(client, app_db, viewer)

    response = client.post(f"/api/journals/{owned.journal.id}/entries", json={"body": "x"})

    assert response.status_code == 403


@pytest.mark.parametrize(
    "make_request",
    [
        lambda c, entry_id: c.get(f"/api/entries/{entry_id}"),
        lambda c, entry_id: c.patch(f"/api/entries/{entry_id}", json={"body": "x"}),
        lambda c, entry_id: c.post(f"/api/entries/{entry_id}/publish"),
        lambda c, entry_id: c.put(
            f"/api/entries/{entry_id}/visibility", json={"visibility": "standing"}
        ),
        lambda c, entry_id: c.post(f"/api/entries/{entry_id}/trash"),
        lambda c, entry_id: c.post(f"/api/entries/{entry_id}/restore"),
    ],
    ids=["get", "patch", "publish", "set_visibility", "trash", "restore"],
)
def test_entry_scoped_endpoints_404_on_garbage_id(
    client: TestClient, owned: Fixture, make_request
) -> None:
    """Every entry-scoped endpoint must 404 uniformly on an id that never existed."""
    response = make_request(client, "not-a-real-entry-id")
    assert response.status_code == 404


# ---------------------------------------------------------------------------
# Trash interactions
# ---------------------------------------------------------------------------


def test_trashed_entry_still_visible_to_journaler_via_get(
    client: TestClient, owned: Fixture
) -> None:
    created = _create(client, owned.journal.id, body="x")
    client.post(f"/api/entries/{created['id']}/publish")
    client.post(f"/api/entries/{created['id']}/trash")

    response = client.get(f"/api/entries/{created['id']}")

    assert response.status_code == 200
    assert response.json()["deleted_at"] is not None


def test_trashed_entry_is_hidden_from_viewer_via_get(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    """Regression test for a trash leak QA found.

    A trashed entry keeps `status=published`, and the viewer branch of
    `visible_entry_filter` did not check `deleted_at` — so an entry that correctly
    vanished from `list_entries` (which filters trash itself) was still readable through
    a single-entry GET. List and detail disagreed about whether a trashed memory was
    still shared. The `deleted_at` check now lives in the viewer branch of the predicate,
    so every read path inherits it; the Journaler still reaches their own trash.
    """
    viewer = make_person(app_db, name="viewer")
    make_grant(app_db, owned.journal, viewer)
    make_audience(app_db, owned.journal, [viewer], name="family", default=True)
    created = _create(client, owned.journal.id, body="x")
    client.post(f"/api/entries/{created['id']}/publish")

    login_as(client, app_db, viewer)
    assert client.get(f"/api/entries/{created['id']}").status_code == 200

    login_as(client, app_db, owned.journaler)
    client.post(f"/api/entries/{created['id']}/trash")

    login_as(client, app_db, viewer)
    assert client.get(f"/api/entries/{created['id']}").status_code == 404

    # The Journaler keeps access — that is what makes the 30-day restore window work.
    login_as(client, app_db, owned.journaler)
    assert client.get(f"/api/entries/{created['id']}").status_code == 200


def test_patch_trashed_entry_conflict_409(client: TestClient, owned: Fixture) -> None:
    created = _create(client, owned.journal.id, body="x")
    client.post(f"/api/entries/{created['id']}/trash")

    response = client.patch(f"/api/entries/{created['id']}", json={"body": "edited"})

    assert response.status_code == 409


def test_publish_trashed_entry_conflict_409(client: TestClient, owned: Fixture) -> None:
    created = _create(client, owned.journal.id, body="x")
    client.post(f"/api/entries/{created['id']}/trash")

    response = client.post(f"/api/entries/{created['id']}/publish")

    assert response.status_code == 409


def test_set_visibility_trashed_entry_conflict_409(client: TestClient, owned: Fixture) -> None:
    created = _create(client, owned.journal.id, body="x")
    client.post(f"/api/entries/{created['id']}/trash")

    response = client.put(
        f"/api/entries/{created['id']}/visibility", json={"visibility": "private"}
    )

    assert response.status_code == 409


def test_restore_never_trashed_is_noop_and_burns_no_rev(client: TestClient, owned: Fixture) -> None:
    created = _create(client, owned.journal.id, body="x")

    response = client.post(f"/api/entries/{created['id']}/restore")

    assert response.status_code == 200
    assert response.json()["deleted_at"] is None
    assert response.json()["rev"] == created["rev"]


def test_trashed_entry_excluded_from_status_filtered_listing(
    client: TestClient, owned: Fixture
) -> None:
    """A trashed entry must not resurface under `?status=draft` or `?status=published`."""
    draft = _create(client, owned.journal.id, body="d")
    client.post(f"/api/entries/{draft['id']}/trash")
    published = _create(client, owned.journal.id, body="p")
    client.post(f"/api/entries/{published['id']}/publish")
    client.post(f"/api/entries/{published['id']}/trash")

    base = f"/api/journals/{owned.journal.id}/entries"
    assert client.get(f"{base}?status=draft").json()["items"] == []
    assert client.get(f"{base}?status=published").json()["items"] == []
    trashed_ids = {e["id"] for e in client.get(f"{base}?status=trashed").json()["items"]}
    assert trashed_ids == {draft["id"], published["id"]}


# ---------------------------------------------------------------------------
# PATCH: omitted vs explicit null (design decision #2 — "verify both halves")
# ---------------------------------------------------------------------------


def test_patch_explicit_null_clears_title(client: TestClient, owned: Fixture) -> None:
    """The other half of design decision #2: an explicit null must actually clear."""
    created = _create(client, owned.journal.id, title="Keep me?", body="x")

    patched = client.patch(f"/api/entries/{created['id']}", json={"title": None})

    assert patched.status_code == 200
    assert patched.json()["title"] is None
    assert patched.json()["body"] == "x"


def test_patch_explicit_null_occurred_start_clears(client: TestClient, owned: Fixture) -> None:
    created = _create(client, owned.journal.id, body="x", occurred_start="1970-01-01")

    patched = client.patch(f"/api/entries/{created['id']}", json={"occurred_start": None})

    assert patched.status_code == 200
    assert patched.json()["occurred_start"] is None


@pytest.mark.parametrize("field", ["body", "occurred_precision"])
def test_patch_explicit_null_on_non_nullable_field_is_422(
    client: TestClient, owned: Fixture, field: str
) -> None:
    """Regression test for a 500 QA found.

    `body` and `occurred_precision` are NOT NULL columns, but `EntryPatch` has to type
    them optional (that is how "omitted" is expressed), so an explicit null passed
    validation and blew up as an unhandled IntegrityError at commit. A model validator
    now rejects clearing them, and the entry is left untouched.
    """
    created = _create(client, owned.journal.id, body="x")

    response = client.patch(f"/api/entries/{created['id']}", json={field: None})

    assert response.status_code == 422
    assert client.get(f"/api/entries/{created['id']}").json()["body"] == "x"


def test_patch_unknown_and_protected_fields_are_ignored(client: TestClient, owned: Fixture) -> None:
    """Confirms design decision #6: extra JSON keys are dropped by Pydantic before the
    service ever sees them, so a client cannot smuggle a status/visibility/id change
    through the generic PATCH endpoint (those each have their own endpoint with its own
    rules).
    """
    created = _create(client, owned.journal.id, body="x")

    response = client.patch(
        f"/api/entries/{created['id']}",
        json={
            "body": "edited",
            "status": "published",
            "visibility": "custom",
            "id": "some-other-id",
            "rev": 999,
            "journal_id": "some-other-journal",
        },
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["body"] == "edited"
    assert payload["status"] == "draft"
    assert payload["visibility"] == "standing"
    assert payload["id"] == created["id"]
    assert payload["rev"] != 999


def test_patch_empty_body_is_noop_and_burns_no_rev(client: TestClient, owned: Fixture) -> None:
    created = _create(client, owned.journal.id, body="x")

    response = client.patch(f"/api/entries/{created['id']}", json={})

    assert response.status_code == 200
    assert response.json()["rev"] == created["rev"]


def test_patch_same_value_burns_no_rev(client: TestClient, owned: Fixture) -> None:
    """Re-sending the field's current value must not look like a change.

    `stamp_sync_columns` explicitly guards against this (a re-assignment of an identical
    value would otherwise burn a rev and push a phantom change to every synced client).
    """
    created = _create(client, owned.journal.id, body="unchanged")

    response = client.patch(f"/api/entries/{created['id']}", json={"body": "unchanged"})

    assert response.status_code == 200
    assert response.json()["rev"] == created["rev"]


# ---------------------------------------------------------------------------
# set_visibility edge cases
# ---------------------------------------------------------------------------


def test_set_visibility_custom_empty_lists_is_legal_journaler_only(
    client: TestClient, owned: Fixture
) -> None:
    created = _create(client, owned.journal.id, body="x")

    response = client.put(
        f"/api/entries/{created['id']}/visibility",
        json={"visibility": "custom", "audience_ids": [], "person_ids": []},
    )

    assert response.status_code == 200
    assert response.json()["visibility"] == "custom"


def test_set_visibility_duplicate_ids_do_not_crash(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    member = make_person(app_db, name="member")
    make_grant(app_db, owned.journal, member)
    audience = make_audience(app_db, owned.journal, [member], name="fam")
    created = _create(client, owned.journal.id, body="x")

    response = client.put(
        f"/api/entries/{created['id']}/visibility",
        json={"visibility": "custom", "audience_ids": [audience.id, audience.id]},
    )

    assert response.status_code == 200
    client.post(f"/api/entries/{created['id']}/publish")
    login_as(client, app_db, member)
    assert client.get(f"/api/entries/{created['id']}").status_code == 200


def test_set_visibility_foreign_journal_audience_rejected_400(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    other_journaler = make_person(app_db, name="other_journaler")
    other_journal = make_journal(app_db, other_journaler, title="Other")
    foreign_member = make_person(app_db, name="foreign_member")
    foreign_audience = make_audience(app_db, other_journal, [foreign_member], name="foreign")
    created = _create(client, owned.journal.id, body="x")

    response = client.put(
        f"/api/entries/{created['id']}/visibility",
        json={"visibility": "custom", "audience_ids": [foreign_audience.id]},
    )

    assert response.status_code == 400


def test_set_visibility_person_without_grant_rejected_400(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    ungranted = make_person(app_db, name="ungranted")
    created = _create(client, owned.journal.id, body="x")

    response = client.put(
        f"/api/entries/{created['id']}/visibility",
        json={"visibility": "custom", "person_ids": [ungranted.id]},
    )

    assert response.status_code == 400


def test_set_visibility_standing_with_targets_rejected_422(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    member = make_person(app_db, name="member")
    make_grant(app_db, owned.journal, member)
    created = _create(client, owned.journal.id, body="x")

    response = client.put(
        f"/api/entries/{created['id']}/visibility",
        json={"visibility": "standing", "person_ids": [member.id]},
    )

    assert response.status_code == 422


def test_set_visibility_idempotent_repeat_burns_no_rev(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    member = make_person(app_db, name="member")
    make_grant(app_db, owned.journal, member)
    audience = make_audience(app_db, owned.journal, [member], name="fam")
    created = _create(client, owned.journal.id, body="x")
    payload = {"visibility": "custom", "audience_ids": [audience.id]}
    first = client.put(f"/api/entries/{created['id']}/visibility", json=payload).json()

    second = client.put(f"/api/entries/{created['id']}/visibility", json=payload).json()

    assert second["rev"] == first["rev"]


# ---------------------------------------------------------------------------
# list_entries filter composition
# ---------------------------------------------------------------------------


def test_list_entries_contradictory_bounds_returns_empty(
    client: TestClient, owned: Fixture
) -> None:
    _create(client, owned.journal.id, body="x", occurred_start="1980-01-01")

    response = client.get(
        f"/api/journals/{owned.journal.id}/entries?occurred_from=1990-01-01&occurred_to=1980-01-01"
    )

    assert response.status_code == 200
    assert response.json()["items"] == []


def test_list_entries_equal_bounds_matches_that_date(client: TestClient, owned: Fixture) -> None:
    on_date = _create(client, owned.journal.id, body="on", occurred_start="1980-06-15")
    _create(client, owned.journal.id, body="off", occurred_start="1980-06-16")

    response = client.get(
        f"/api/journals/{owned.journal.id}/entries?occurred_from=1980-06-15&occurred_to=1980-06-15"
    )

    assert [e["id"] for e in response.json()["items"]] == [on_date["id"]]


def test_list_entries_occurred_end_null_still_matches_start_bound(
    client: TestClient, owned: Fixture
) -> None:
    """An entry with `occurred_start` set but `occurred_end` null must not be excluded —
    the filters only ever look at `occurred_start`.
    """
    entry = _create(client, owned.journal.id, body="x", occurred_start="1980-01-01")
    assert entry["occurred_end"] is None

    response = client.get(f"/api/journals/{owned.journal.id}/entries?occurred_from=1970-01-01")

    assert [e["id"] for e in response.json()["items"]] == [entry["id"]]


def test_list_entries_invalid_status_enum_422(client: TestClient, owned: Fixture) -> None:
    response = client.get(f"/api/journals/{owned.journal.id}/entries?status=not-a-status")
    assert response.status_code == 422


def test_list_entries_invalid_visibility_enum_422(client: TestClient, owned: Fixture) -> None:
    response = client.get(f"/api/journals/{owned.journal.id}/entries?visibility=not-a-visibility")
    assert response.status_code == 422


def test_list_entries_nonexistent_journal_404_for_stranger_and_typo(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    """Contrast with `test_create_entry_as_stranger_leaks_journal_existence_via_403`: this
    read path (correctly) treats "can't see it" and "doesn't exist" as the same 404,
    which is the behavior the write path should match but currently doesn't.
    """
    stranger = make_person(app_db, name="stranger")
    login_as(client, app_db, stranger)

    real_journal_response = client.get(f"/api/journals/{owned.journal.id}/entries")
    typo_response = client.get("/api/journals/does-not-exist/entries")

    assert real_journal_response.status_code == 404
    assert typo_response.status_code == 404
