"""`POST /api/dev/bulk-entries`: gated by EVERTOLD_DEV_SEED_API, off by default.

Separate flag from EVERTOLD_DEV_MAILBOX_API on purpose — this route writes arbitrary
entries to any journal_id with no auth check, a different blast radius than the
read-only mailbox dump.
"""

from pathlib import Path

import pytest
import sqlalchemy as sa
from conftest import _app_client
from factories import make_journal, make_person, make_steward
from fastapi.testclient import TestClient

from evertold import db
from evertold.config import get_settings
from evertold.models import Entry, Journal, Person


def _enable_dev_seed_api(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("EVERTOLD_DEV_SEED_API", "true")
    monkeypatch.setenv("EVERTOLD_COOKIE_SECURE", "0")
    get_settings.cache_clear()


def test_bulk_entries_route_is_absent_by_default(client: TestClient) -> None:
    response = client.post("/api/dev/bulk-entries", json={"journal_id": "x", "count": 5})

    assert response.status_code == 404


def test_bulk_entries_route_writes_deterministic_entries_when_enabled(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _enable_dev_seed_api(monkeypatch, tmp_path)

    with _app_client() as test_client:
        with db.session_scope() as session:
            journaler = make_person(session, name="Harold")
            journal = make_journal(session, journaler)
            journal_id = journal.id

        response = test_client.post(
            "/api/dev/bulk-entries", json={"journal_id": journal_id, "count": 5}
        )

        assert response.status_code == 200, response.text
        assert response.json() == {"created": 5}

        with db.session_scope() as session:
            count = session.scalar(
                sa.select(sa.func.count()).select_from(Entry).where(Entry.journal_id == journal_id)
            )
        assert count == 5


def test_bulk_entries_route_404s_for_an_unknown_journal(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _enable_dev_seed_api(monkeypatch, tmp_path)

    with _app_client() as test_client:
        response = test_client.post(
            "/api/dev/bulk-entries", json={"journal_id": "no-such-journal", "count": 5}
        )

    assert response.status_code == 404


def test_bulk_entries_route_clamps_count_above_one_thousand(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _enable_dev_seed_api(monkeypatch, tmp_path)

    with _app_client() as test_client:
        with db.session_scope() as session:
            journaler = make_person(session, name="Marjorie")
            journal = make_journal(session, journaler)
            journal_id = journal.id

        response = test_client.post(
            "/api/dev/bulk-entries", json={"journal_id": journal_id, "count": 1001}
        )

    assert response.status_code == 422


def test_bulk_entries_route_rejects_a_non_positive_count(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _enable_dev_seed_api(monkeypatch, tmp_path)

    with _app_client() as test_client:
        with db.session_scope() as session:
            journaler = make_person(session, name="Ruth")
            journal = make_journal(session, journaler)
            journal_id = journal.id

        response = test_client.post(
            "/api/dev/bulk-entries", json={"journal_id": journal_id, "count": 0}
        )

    assert response.status_code == 422


def test_bulk_entries_route_rejects_a_negative_count(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """`count=-1` violates `ge=1`, a different constraint than the `count=0` case above —
    confirm it 422s rather than assuming `ge=1` also blocks negatives for free."""
    _enable_dev_seed_api(monkeypatch, tmp_path)

    with _app_client() as test_client:
        with db.session_scope() as session:
            journaler = make_person(session, name="Ruth")
            journal = make_journal(session, journaler)
            journal_id = journal.id

        response = test_client.post(
            "/api/dev/bulk-entries", json={"journal_id": journal_id, "count": -1}
        )

    assert response.status_code == 422


def test_bulk_entries_route_accepts_count_at_the_minimum_boundary(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """`count=1`, the smallest value `ge=1` allows, must actually write one entry."""
    _enable_dev_seed_api(monkeypatch, tmp_path)

    with _app_client() as test_client:
        with db.session_scope() as session:
            journaler = make_person(session, name="Ruth")
            journal = make_journal(session, journaler)
            journal_id = journal.id

        response = test_client.post(
            "/api/dev/bulk-entries", json={"journal_id": journal_id, "count": 1}
        )

        assert response.status_code == 200, response.text
        assert response.json() == {"created": 1}

        with db.session_scope() as session:
            count = session.scalar(
                sa.select(sa.func.count()).select_from(Entry).where(Entry.journal_id == journal_id)
            )
        assert count == 1


# ~4.74s serial (2026-09-08): writes 1000 entries through the API in one request.
@pytest.mark.slow
def test_bulk_entries_route_accepts_count_at_the_maximum_boundary(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """`count=1000`, the largest value `le=1000` allows, must actually write all 1000 —
    the `count=1001` test only pins the clamp, not that the boundary itself is inclusive."""
    _enable_dev_seed_api(monkeypatch, tmp_path)

    with _app_client() as test_client:
        with db.session_scope() as session:
            journaler = make_person(session, name="Ruth")
            journal = make_journal(session, journaler)
            journal_id = journal.id

        response = test_client.post(
            "/api/dev/bulk-entries", json={"journal_id": journal_id, "count": 1000}
        )

        assert response.status_code == 200, response.text
        assert response.json() == {"created": 1000}

        with db.session_scope() as session:
            count = session.scalar(
                sa.select(sa.func.count()).select_from(Entry).where(Entry.journal_id == journal_id)
            )
        assert count == 1000


def test_bulk_entries_route_404s_for_an_empty_string_journal_id(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """An empty string is a well-formed `str`, so pydantic lets it through; `db.get` must
    then cleanly miss and 404 rather than raising."""
    _enable_dev_seed_api(monkeypatch, tmp_path)

    with _app_client() as test_client:
        response = test_client.post("/api/dev/bulk-entries", json={"journal_id": "", "count": 5})

    assert response.status_code == 404


def test_bulk_entries_route_rejects_a_non_string_journal_id(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _enable_dev_seed_api(monkeypatch, tmp_path)

    with _app_client() as test_client:
        response = test_client.post("/api/dev/bulk-entries", json={"journal_id": 123, "count": 5})

    assert response.status_code == 422


def test_bulk_entries_route_rejects_a_null_journal_id(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _enable_dev_seed_api(monkeypatch, tmp_path)

    with _app_client() as test_client:
        response = test_client.post("/api/dev/bulk-entries", json={"journal_id": None, "count": 5})

    assert response.status_code == 422


def test_bulk_entries_route_rejects_a_non_integer_count(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _enable_dev_seed_api(monkeypatch, tmp_path)

    with _app_client() as test_client:
        with db.session_scope() as session:
            journaler = make_person(session, name="Ruth")
            journal = make_journal(session, journaler)
            journal_id = journal.id

        response = test_client.post(
            "/api/dev/bulk-entries", json={"journal_id": journal_id, "count": 5.5}
        )

    assert response.status_code == 422


def test_bulk_entries_route_rejects_a_missing_journal_id(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Omitting a required field must 422 with a body that names it, not a 500."""
    _enable_dev_seed_api(monkeypatch, tmp_path)

    with _app_client() as test_client:
        response = test_client.post("/api/dev/bulk-entries", json={"count": 5})

    assert response.status_code == 422
    detail = response.json()["detail"]
    assert any("journal_id" in error["loc"] for error in detail)


def test_steward_route_is_absent_by_default(client: TestClient) -> None:
    response = client.post("/api/dev/steward", json={"display_name": "Extra", "password": "x"})

    assert response.status_code == 404


def test_steward_route_creates_a_bare_second_steward_with_no_journal(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The `/journal`-less twin of `/steward-with-journal`, so `multi-role.spec.ts` can
    exercise `POST /admin/people/{id}/journal`'s UI path against an isolated Steward the
    shared bootstrapped Steward (which every other spec assumes owns no journal) never
    touches."""
    _enable_dev_seed_api(monkeypatch, tmp_path)

    with _app_client() as test_client:
        with db.session_scope() as session:
            make_steward(session, name="Original Steward")

        response = test_client.post(
            "/api/dev/steward",
            json={"display_name": "Second Steward", "password": "correct-horse-battery"},
        )

        assert response.status_code == 201, response.text
        body = response.json()
        assert set(body) == {"person_id"}

        with db.session_scope() as session:
            steward_count = session.scalar(
                sa.select(sa.func.count()).select_from(Person).where(Person.is_steward.is_(True))
            )
            journal_count = session.scalar(sa.select(sa.func.count()).select_from(Journal))
        assert steward_count == 2
        assert journal_count == 0

        login = test_client.post(
            "/api/auth/login",
            json={"display_name": "Second Steward", "password": "correct-horse-battery"},
        )
        assert login.status_code == 200, login.text
        me = login.json()
        assert me["id"] == body["person_id"]
        assert me["is_steward"] is True


def test_steward_with_journal_route_is_absent_by_default(client: TestClient) -> None:
    response = client.post(
        "/api/dev/steward-with-journal", json={"display_name": "Extra", "password": "x"}
    )

    assert response.status_code == 404


def test_steward_with_journal_route_creates_a_second_steward_who_can_log_in(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The public bootstrap flow permits exactly one Steward — this route exists so the e2e
    suite can exercise "a Steward who writes" without giving the shared bootstrapped Steward a
    journal, which would break every other spec's assumption that Steward owns no journal."""
    _enable_dev_seed_api(monkeypatch, tmp_path)

    with _app_client() as test_client:
        with db.session_scope() as session:
            make_steward(session, name="Original Steward")

        response = test_client.post(
            "/api/dev/steward-with-journal",
            json={"display_name": "Second Steward", "password": "correct-horse-battery"},
        )

        assert response.status_code == 201, response.text
        body = response.json()
        assert set(body) == {"person_id", "journal_id"}

        with db.session_scope() as session:
            steward_count = session.scalar(
                sa.select(sa.func.count()).select_from(Person).where(Person.is_steward.is_(True))
            )
        assert steward_count == 2

        login = test_client.post(
            "/api/auth/login",
            json={"display_name": "Second Steward", "password": "correct-horse-battery"},
        )
        assert login.status_code == 200, login.text
        me = login.json()
        assert me["id"] == body["person_id"]
        assert me["is_steward"] is True


def test_bulk_entries_route_rejects_a_missing_count(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Omitting a required field must 422 with a body that names it, not a 500."""
    _enable_dev_seed_api(monkeypatch, tmp_path)

    with _app_client() as test_client:
        with db.session_scope() as session:
            journaler = make_person(session, name="Ruth")
            journal = make_journal(session, journaler)
            journal_id = journal.id

        response = test_client.post("/api/dev/bulk-entries", json={"journal_id": journal_id})

    assert response.status_code == 422
    detail = response.json()["detail"]
    assert any("count" in error["loc"] for error in detail)
