"""`main.py::_lifespan` scheduler wiring.

The phase-1 email handoff refactored `_lifespan` from "cadence owns its own
`BackgroundScheduler`" to "cadence and email share one scheduler, started once after both
jobs are registered" (cadence's own `.start()` call was removed). That refactor had zero
direct coverage: every app-backed test disables both jobs via the autouse
`_disable_cadence_scheduler`/`_disable_email_worker` fixtures, so a real dual-job boot was
never exercised end-to-end. These tests patch `BackgroundScheduler` itself so the wiring can
be asserted without a live background thread.
"""

from collections.abc import Iterator
from contextlib import nullcontext
from pathlib import Path
from typing import Any

import pytest
from conftest import _app_client

from evertold import main as main_module


class _RecordingScheduler:
    """Stands in for `apscheduler.schedulers.background.BackgroundScheduler`."""

    instances: list["_RecordingScheduler"] = []

    def __init__(self, *args: object, **kwargs: object) -> None:
        self.jobs: list[dict[str, Any]] = []
        self.started = False
        self.shutdown_calls: list[bool] = []
        _RecordingScheduler.instances.append(self)

    def add_job(self, func: object, trigger: str, **kwargs: Any) -> None:
        self.jobs.append({"func": func, "trigger": trigger, **kwargs})

    def start(self) -> None:
        self.started = True

    def shutdown(self, wait: bool = True) -> None:
        self.shutdown_calls.append(wait)


@pytest.fixture(autouse=True)
def _patch_scheduler(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    _RecordingScheduler.instances = []
    monkeypatch.setattr(main_module, "BackgroundScheduler", _RecordingScheduler)
    yield
    _RecordingScheduler.instances = []


def test_dual_job_boot_shares_one_scheduler_instance(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("EVERTOLD_CADENCE_ENABLED", "true")
    monkeypatch.setenv("EVERTOLD_MAIL_ENABLED", "true")

    with _app_client():
        assert len(_RecordingScheduler.instances) == 1
        scheduler = _RecordingScheduler.instances[0]
        job_ids = {job["id"] for job in scheduler.jobs}
        # `digest_enabled` defaults true, so a mail-enabled boot also schedules the digest.
        assert job_ids == {"cadence", "email", "digest"}
        assert scheduler.started is True

    assert scheduler.shutdown_calls == [False]


def test_dual_job_boot_only_cadence_gets_an_immediate_run(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A fresh boot should surface a question immediately (cadence) but must NOT fire a
    burst of queued mail before an operator can intervene (email) — see the plan's explicit
    invariant, restated in `_lifespan`'s docstring."""
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("EVERTOLD_CADENCE_ENABLED", "true")
    monkeypatch.setenv("EVERTOLD_MAIL_ENABLED", "true")

    with _app_client():
        scheduler = _RecordingScheduler.instances[0]
        jobs_by_id = {job["id"]: job for job in scheduler.jobs}
        assert jobs_by_id["cadence"]["next_run_time"] is not None
        assert "next_run_time" not in jobs_by_id["email"]
        # Same reasoning as email: a restart must not fire a digest sweep before an operator
        # can intervene.
        assert "next_run_time" not in jobs_by_id["digest"]


def test_email_only_boot_still_builds_and_starts_a_scheduler(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Covers the `scheduler = scheduler or BackgroundScheduler(...)` fallback branch taken
    when cadence is off and email is the only job registered."""
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("EVERTOLD_CADENCE_ENABLED", "false")
    monkeypatch.setenv("EVERTOLD_MAIL_ENABLED", "true")

    with _app_client():
        assert len(_RecordingScheduler.instances) == 1
        scheduler = _RecordingScheduler.instances[0]
        # `digest_enabled` defaults true and shares the same `mail_enabled` gate as email.
        assert [job["id"] for job in scheduler.jobs] == ["email", "digest"]
        assert scheduler.started is True


def test_both_jobs_disabled_never_builds_a_scheduler(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """`db_optimize_enabled` defaults true, so this test only proves "no scheduler" because
    conftest's autouse `_disable_db_optimize_job` fixture also forces it off for every test
    in the suite. Set it explicitly here too so the test's own name and intent stay true
    even if that autouse fixture is ever narrowed or removed."""
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("EVERTOLD_CADENCE_ENABLED", "false")
    monkeypatch.setenv("EVERTOLD_MAIL_ENABLED", "false")
    monkeypatch.setenv("EVERTOLD_DB_OPTIMIZE_ENABLED", "false")

    with _app_client():
        assert _RecordingScheduler.instances == []


def test_db_optimize_only_boot_builds_a_scheduler_with_the_right_interval(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Handoff's named gap: nothing asserted the job is present (with the right id, trigger
    unit, and no `next_run_time`) when the flag is on, the way
    `test_email_only_boot_still_builds_and_starts_a_scheduler` does for email/digest.
    Overrides conftest's autouse `_disable_db_optimize_job` fixture back to enabled."""
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("EVERTOLD_CADENCE_ENABLED", "false")
    monkeypatch.setenv("EVERTOLD_MAIL_ENABLED", "false")
    monkeypatch.setenv("EVERTOLD_DB_OPTIMIZE_ENABLED", "true")
    monkeypatch.setenv("EVERTOLD_DB_OPTIMIZE_TICK_HOURS", "6")

    with _app_client():
        assert len(_RecordingScheduler.instances) == 1
        scheduler = _RecordingScheduler.instances[0]
        assert [job["id"] for job in scheduler.jobs] == ["db_optimize"]
        job = scheduler.jobs[0]
        assert job["trigger"] == "interval"
        assert job["hours"] == 6
        # No `next_run_time`: the connect-time `PRAGMA optimize=0x10002` already covers
        # first boot, so firing the periodic form immediately too would just re-ANALYZE.
        assert "next_run_time" not in job
        assert scheduler.started is True


def test_transcriber_check_runs_only_on_a_host_with_a_token(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Not at boot either: a worker starting with the app has not had time to call yet. The
    no-token half is `test_both_jobs_disabled_never_builds_a_scheduler`."""
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("EVERTOLD_TRANSCRIBER_TOKEN", "s" * 40)

    with _app_client():
        [job] = _RecordingScheduler.instances[0].jobs
        assert job["id"] == "transcriber_check"
        assert job["func"] is main_module._transcriber_check_job
        assert "next_run_time" not in job


def test_transcriber_check_job_never_lets_an_exception_escape(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def boom(_session: object) -> None:
        raise RuntimeError("database is locked")

    monkeypatch.setattr(main_module, "warn_if_missing", boom)
    monkeypatch.setattr(main_module.db, "session_scope", lambda: nullcontext(object()))

    main_module._transcriber_check_job()

    assert "Transcriber check crashed" in caplog.text


def test_db_optimize_job_shares_the_scheduler_with_cadence_and_email(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """All four jobs (cadence, email, digest, db_optimize) must land on the same shared
    `BackgroundScheduler`, exactly like the email/digest pairing already asserted above --
    not a second scheduler instance and not a second `.start()`/`.shutdown()` pair."""
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("EVERTOLD_CADENCE_ENABLED", "true")
    monkeypatch.setenv("EVERTOLD_MAIL_ENABLED", "true")
    monkeypatch.setenv("EVERTOLD_DB_OPTIMIZE_ENABLED", "true")

    with _app_client():
        assert len(_RecordingScheduler.instances) == 1
        scheduler = _RecordingScheduler.instances[0]
        job_ids = {job["id"] for job in scheduler.jobs}
        assert job_ids == {"cadence", "email", "digest", "db_optimize"}
        assert scheduler.started is True

    assert scheduler.shutdown_calls == [False]
