"""`POST /api/dev/run-jobs`: gated by EVERTOLD_DEV_MAILBOX_API, same as `/dev/mailbox`.

Runs one digest sweep + one email-worker tick synchronously, so the e2e suite can drive
delivery deterministically instead of waiting on the real background schedulers.
"""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa
from conftest import _app_client
from factories import (
    make_audience,
    make_entry,
    make_grant,
    make_journal,
    make_link_payload,
    make_person,
)
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from evertold import db
from evertold.config import get_settings
from evertold.mail import queue
from evertold.models import Entry

# A Sunday at the default digest moment (weekday=6, hour=8 UTC) — mirrors
# `test_digest_tick.py::_SUNDAY_MOMENT`. Kept local rather than imported so this file's
# fixtures stand alone.
_SUNDAY_MOMENT = datetime(2026, 8, 2, 8, 0, tzinfo=UTC)


def _enable_dev_mailbox_api(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("EVERTOLD_MAIL_ENABLED", "true")
    monkeypatch.setenv("EVERTOLD_DEV_MAILBOX", "true")
    monkeypatch.setenv("EVERTOLD_DEV_MAILBOX_API", "true")
    monkeypatch.setenv("EVERTOLD_COOKIE_SECURE", "0")
    get_settings.cache_clear()


def _set_updated_at(session: Session, entry: Entry, when: datetime) -> None:
    session.execute(sa.update(Entry).where(Entry.id == entry.id).values(updated_at=when))
    session.commit()
    session.expire_all()


def test_run_jobs_route_is_absent_by_default(client: TestClient) -> None:
    response = client.post("/api/dev/run-jobs")

    assert response.status_code == 404


def test_run_jobs_route_sends_a_queued_message(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("EVERTOLD_MAIL_ENABLED", "true")
    monkeypatch.setenv("EVERTOLD_DEV_MAILBOX", "true")
    monkeypatch.setenv("EVERTOLD_DEV_MAILBOX_API", "true")
    monkeypatch.setenv("EVERTOLD_COOKIE_SECURE", "0")
    get_settings.cache_clear()

    with _app_client() as test_client:
        with db.session_scope() as session:
            person = make_person(session, name="Mary")
            person.email = "mary@example.com"
            session.commit()
            job = queue.enqueue(
                session,
                person_id=person.id,
                kind="link",
                payload=make_link_payload(session, person),
            )
            assert job is not None

        response = test_client.post("/api/dev/run-jobs")

        assert response.status_code == 200
        body = response.json()
        assert body["sent"] == 1
        assert body["failed"] == 0

        mailbox_dir = tmp_path / "data" / "dev-mail"
        assert len(list(mailbox_dir.glob("*.json"))) == 1


def test_run_jobs_route_reports_the_digest_sweep_count(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """No candidates, no journal — proves the digest sweep runs and reports zero rather than
    the route silently skipping it."""
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("EVERTOLD_MAIL_ENABLED", "true")
    monkeypatch.setenv("EVERTOLD_DEV_MAILBOX", "true")
    monkeypatch.setenv("EVERTOLD_DEV_MAILBOX_API", "true")
    monkeypatch.setenv("EVERTOLD_COOKIE_SECURE", "0")
    get_settings.cache_clear()

    with _app_client() as test_client:
        response = test_client.post("/api/dev/run-jobs")

    assert response.status_code == 200
    body = response.json()
    assert body == {"digest_queued": 0, "sent": 0, "failed": 0}


def test_run_jobs_route_treats_an_explicit_empty_body_the_same_as_no_body(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """`payload: RunJobsIn | None = None` takes a different branch for an omitted body
    (`payload is None`) than for `{}` (a real `RunJobsIn(now=None)`). Both must behave
    identically — this pins the `{}` branch, which the existing zero-count test never
    exercises."""
    _enable_dev_mailbox_api(monkeypatch, tmp_path)

    with _app_client() as test_client:
        response = test_client.post("/api/dev/run-jobs", json={})

    assert response.status_code == 200
    assert response.json() == {"digest_queued": 0, "sent": 0, "failed": 0}


def test_run_jobs_route_reports_a_failed_send_not_just_sent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The existing route tests only ever see `failed == 0`. A malformed job (mirrors
    `test_mail_worker.py::test_worker_survives_an_answered_job_with_no_entry_id`) proves the
    route's `failed` count is wired to the real per-job failure path, not hardcoded."""
    _enable_dev_mailbox_api(monkeypatch, tmp_path)

    with _app_client() as test_client:
        with db.session_scope() as session:
            person = make_person(session, name="Ruth")
            person.email = "ruth@example.com"
            session.commit()
            job = queue.enqueue(
                session,
                person_id=person.id,
                kind="answered",
                payload={"prompt_id": "p-1"},  # missing entry_id -> malformed
                dedupe_key="answered:malformed",
            )
            assert job is not None

        response = test_client.post("/api/dev/run-jobs")

    assert response.status_code == 200
    body = response.json()
    assert body["sent"] == 0
    assert body["failed"] == 1


def test_run_jobs_route_now_override_actually_drives_the_digest_window(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The handoff calls out that the e2e spec depends on `now` genuinely reaching
    `run_digest_tick`, not being silently ignored in favour of the real clock. Proves it
    both ways through the HTTP route itself: the same candidate is skipped when `now` is
    before this week's moment and queued when it is after."""
    _enable_dev_mailbox_api(monkeypatch, tmp_path)

    with _app_client() as test_client:
        with db.session_scope() as session:
            mary = make_person(session, name="Mary")
            ruth = make_person(session, name="Ruth")
            ruth.email = "ruth@example.com"
            session.commit()
            journal = make_journal(session, mary)
            make_audience(session, journal, [ruth], default=True)
            make_grant(session, journal, ruth)
            entry = make_entry(session, journal, title="Recent")
            _set_updated_at(session, entry, _SUNDAY_MOMENT - timedelta(hours=1))

        before = test_client.post(
            "/api/dev/run-jobs",
            json={"now": (_SUNDAY_MOMENT - timedelta(hours=1)).isoformat()},
        )
        assert before.status_code == 200
        assert before.json()["digest_queued"] == 0

        after = test_client.post(
            "/api/dev/run-jobs",
            json={"now": (_SUNDAY_MOMENT + timedelta(hours=1)).isoformat()},
        )
        assert after.status_code == 200
        assert after.json()["digest_queued"] == 1


def test_run_jobs_route_crashes_on_a_naive_now_instead_of_a_clean_422(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """`RunJobsIn.now` is typed `datetime | None` with no timezone constraint, so pydantic
    happily parses an offset-less ISO string into a naive `datetime`. That naive value then
    reaches `run_digest_tick`, which explicitly raises `ValueError` for exactly this case
    (`"run_digest_tick requires an aware now"`) — but `dev.py` never catches it and it is not
    in `main.py`'s `_ERROR_MAP`, so the request dies with an unhandled exception instead of a
    422. Dev-only and flag-gated, but still a real crash on syntactically valid input; pinned
    here rather than silently accepted."""
    _enable_dev_mailbox_api(monkeypatch, tmp_path)

    with _app_client() as test_client, pytest.raises(ValueError, match="aware now"):
        test_client.post("/api/dev/run-jobs", json={"now": "2026-08-02T09:00:00"})
