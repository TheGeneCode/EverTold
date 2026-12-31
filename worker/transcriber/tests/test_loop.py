from __future__ import annotations

import json
import logging
import threading
from dataclasses import replace
from pathlib import Path

import httpx
import pytest
from conftest import TOKEN, FakeApp, FakeEngine

from evertold_transcriber.client import AppClient, TranscriptionOff
from evertold_transcriber.config import WorkerConfig
from evertold_transcriber.engine import EngineInterrupted
from evertold_transcriber.loop import Hooks, process_one, run

CFG = WorkerConfig(base_url="http://app:8000", token=TOKEN, once=True)


def test_process_one_happy_path_posts_result_and_removes_temp(
    app: FakeApp, client: AppClient, tmp_path: Path
) -> None:
    app.claims = [app.job()]
    engine = FakeEngine()

    assert process_one(client, engine, tmp_path) is True

    body = json.loads(app.paths("/result")[0].content)
    assert body == {
        "lease_id": "lease1",
        "transcript": "hello",
        "duration_ms": 1500,
        "engine": "fake/test",
    }
    assert not engine.paths[0].exists()
    assert list(tmp_path.iterdir()) == []


def test_process_one_engine_error_reports_fail(
    app: FakeApp, client: AppClient, tmp_path: Path
) -> None:
    app.claims = [app.job()]
    engine = FakeEngine(exc=RuntimeError("bad audio"))

    assert process_one(client, engine, tmp_path) is True

    assert app.paths("/result") == []
    reason = json.loads(app.paths("/fail")[0].content)["reason"]
    assert reason.startswith("RuntimeError: bad audio")
    assert not engine.paths[0].exists()


def test_process_one_lease_lost_on_result_is_dropped(
    app: FakeApp, client: AppClient, tmp_path: Path
) -> None:
    app.claims = [app.job()]
    app.result_status = 409

    assert process_one(client, FakeEngine(), tmp_path) is True

    assert app.paths("/fail") == []
    assert list(tmp_path.iterdir()) == []


def test_process_one_lease_lost_on_download_is_dropped(
    app: FakeApp, client: AppClient, tmp_path: Path
) -> None:
    app.claims = [app.job()]
    app.blob_status = 409
    engine = FakeEngine()

    assert process_one(client, engine, tmp_path) is True

    assert engine.paths == []
    assert app.paths("/fail") == []


def test_process_one_returns_false_on_204(app: FakeApp, client: AppClient, tmp_path: Path) -> None:
    assert process_one(client, FakeEngine(), tmp_path) is False
    assert app.paths("/blob") == []


def test_process_one_keyboard_interrupt_never_calls_fail(
    app: FakeApp, client: AppClient, tmp_path: Path
) -> None:
    app.claims = [app.job()]
    engine = FakeEngine(exc=KeyboardInterrupt())

    with pytest.raises(KeyboardInterrupt):
        process_one(client, engine, tmp_path)

    assert app.paths("/fail") == []
    assert not engine.paths[0].exists()


def test_run_once_drains_then_exits(app: FakeApp, client: AppClient) -> None:
    app.claims = [app.job(1), app.job(2)]

    run(CFG, client, FakeEngine(), sleep=lambda _s: pytest.fail("must not sleep"))

    assert len(app.paths("/result")) == 2


def test_run_backs_off_on_transport_error(app: FakeApp, client: AppClient) -> None:
    app.claims = [httpx.ConnectError("down"), httpx.ConnectError("down")]
    slept: list[float] = []

    run(CFG, client, FakeEngine(), sleep=slept.append)

    assert slept == [5, 10]


def test_run_backs_off_on_5xx(app: FakeApp, client: AppClient) -> None:
    app.claims = [httpx.Response(503)]
    slept: list[float] = []

    run(CFG, client, FakeEngine(), sleep=slept.append)

    assert slept == [5]


def test_run_sleeps_long_when_off_then_resumes(app: FakeApp, client: AppClient) -> None:
    app.claims = [httpx.Response(404)]
    slept: list[float] = []
    cfg = WorkerConfig(base_url="http://app:8000", token=TOKEN, once=False, idle_seconds=3.0)

    stop = threading.Event()

    def sleep(seconds: float) -> None:
        slept.append(seconds)
        stop.set()

    run(cfg, client, FakeEngine(), sleep=sleep, stop=stop)

    assert slept == [30.0]
    assert app.paths("/fail") == []


def test_run_once_returns_when_off(app: FakeApp, client: AppClient) -> None:
    app.claims = [httpx.Response(404)]

    run(CFG, client, FakeEngine(), sleep=lambda _s: pytest.fail("must not sleep"))


def test_run_unauthorised_propagates(app: FakeApp, client: AppClient) -> None:
    app.claims = [httpx.Response(401)]

    with pytest.raises(httpx.HTTPStatusError):
        run(CFG, client, FakeEngine(), sleep=lambda _s: None)


def test_process_one_blob_404_reports_fail(app: FakeApp, client: AppClient, tmp_path: Path) -> None:
    app.claims = [app.job()]
    app.blob_status = 404
    engine = FakeEngine()

    assert process_one(client, engine, tmp_path) is True

    assert engine.paths == []
    assert "HTTPStatusError" in json.loads(app.paths("/fail")[0].content)["reason"]
    assert list(tmp_path.iterdir()) == []


def test_process_one_fail_404_raises_transcription_off(
    app: FakeApp, client: AppClient, tmp_path: Path
) -> None:
    app.claims = [app.job()]
    app.fail_status = 404

    with pytest.raises(TranscriptionOff):
        process_one(client, FakeEngine(exc=RuntimeError("bad audio")), tmp_path)

    assert list(tmp_path.iterdir()) == []


def test_process_one_transient_result_error_propagates_without_fail(
    app: FakeApp, client: AppClient, tmp_path: Path
) -> None:
    app.claims = [app.job()]
    app.result_status = 503

    with pytest.raises(httpx.HTTPStatusError):
        process_one(client, FakeEngine(), tmp_path)

    assert app.paths("/fail") == []
    assert list(tmp_path.iterdir()) == []


def test_process_one_rejected_result_reports_fail(
    app: FakeApp, client: AppClient, tmp_path: Path
) -> None:
    app.claims = [app.job()]
    app.result_status = 422

    assert process_one(client, FakeEngine(), tmp_path) is True

    assert len(app.paths("/fail")) == 1


def test_process_one_fail_reason_is_truncated(
    app: FakeApp, client: AppClient, tmp_path: Path
) -> None:
    app.claims = [app.job()]

    process_one(client, FakeEngine(exc=RuntimeError("x" * 2000)), tmp_path)

    assert len(json.loads(app.paths("/fail")[0].content)["reason"]) == 500


def test_process_one_malformed_attachment_id_stays_inside_workdir(
    app: FakeApp, client: AppClient, tmp_path: Path
) -> None:
    workdir = tmp_path / "work"
    workdir.mkdir()
    app.claims = [
        httpx.Response(
            200,
            json={
                "attachment_id": "../evil",
                "lease_id": "l",
                "mime": "audio/ogg",
                "size_bytes": 4,
            },
        )
    ]
    engine = FakeEngine()

    process_one(client, engine, workdir)

    assert engine.paths[0].parent == workdir


def test_run_backoff_resets_after_a_handled_job(app: FakeApp, client: AppClient) -> None:
    app.claims = [httpx.ConnectError("down"), app.job(), httpx.ConnectError("down")]
    slept: list[float] = []

    run(CFG, client, FakeEngine(), sleep=slept.append)

    assert slept == [5, 5]


def test_run_stop_already_set_claims_nothing(app: FakeApp, client: AppClient) -> None:
    stop = threading.Event()
    stop.set()
    app.claims = [app.job()]

    run(CFG, client, FakeEngine(), sleep=lambda _s: pytest.fail("must not sleep"), stop=stop)

    assert app.calls == []


def test_run_keyboard_interrupt_exits_cleanly_without_fail(app: FakeApp, client: AppClient) -> None:
    app.claims = [app.job()]

    run(CFG, client, FakeEngine(exc=KeyboardInterrupt()), sleep=lambda _s: None)

    assert app.paths("/fail") == []


def test_claim_404_raises_transcription_off(app: FakeApp, client: AppClient) -> None:
    app.claims = [httpx.Response(404)]

    with pytest.raises(TranscriptionOff):
        client.claim()


def test_bearer_header_sent_and_token_never_logged(
    app: FakeApp, client: AppClient, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    app.claims = [app.job()]
    caplog.set_level(logging.DEBUG)

    process_one(client, FakeEngine(), tmp_path)

    assert app.calls
    assert all(c.headers["authorization"] == f"Bearer {TOKEN}" for c in app.calls)
    assert TOKEN not in caplog.text
    assert "hello" not in caplog.text


def test_run_hold_claims_nothing(
    app: FakeApp, client: AppClient, caplog: pytest.LogCaptureFixture
) -> None:
    reasons = ["a game is running", "a game is running", None]
    calls_while_held: list[int] = []
    emptied: list[int] = []
    hooks = Hooks(hold=lambda: reasons.pop(0), on_empty=lambda: emptied.append(1))
    caplog.set_level(logging.INFO)

    run(
        CFG,
        client,
        FakeEngine(),
        sleep=lambda _s: calls_while_held.append(len(app.calls)),
        hooks=hooks,
    )

    assert calls_while_held == [0, 0]
    assert len(emptied) == 2  # once per held pass; --once returns without pausing
    assert caplog.text.count("Not asking for recordings: a game is running") == 1
    assert caplog.text.count("Asking for recordings again") == 1


def test_run_refused_keeps_running_when_asked(app: FakeApp, client: AppClient) -> None:
    app.claims = [httpx.Response(401), httpx.Response(204)]
    stop = threading.Event()
    slept: list[float] = []

    def _sleep(seconds: float) -> None:
        slept.append(seconds)
        if len(slept) == 2:
            stop.set()

    run(
        replace(CFG, once=False),
        client,
        FakeEngine(),
        sleep=_sleep,
        stop=stop,
        hooks=Hooks(refused_retry_seconds=3600),
    )

    assert slept == [3600, CFG.idle_seconds]
    assert len(app.paths("/claim")) == 2


def test_run_empties_a_given_workdir(app: FakeApp, client: AppClient, tmp_path: Path) -> None:
    workdir = tmp_path / "work"
    workdir.mkdir()
    leftover = workdir / "att0.audio"
    leftover.write_bytes(b"OggS")
    seen_before_first_claim: list[bool] = []

    def _hold() -> str | None:
        seen_before_first_claim.append(leftover.exists())
        return None

    run(CFG, client, FakeEngine(), hooks=Hooks(hold=_hold), workdir=workdir)

    assert seen_before_first_claim == [False]


def test_interrupted_job_reports_fail(app: FakeApp, client: AppClient, tmp_path: Path) -> None:
    app.claims = [app.job()]
    engine = FakeEngine(exc=EngineInterrupted("a game is running"))

    assert process_one(client, engine, tmp_path) is True

    assert app.paths("/result") == []
    [request] = app.paths("/fail")
    assert json.loads(request.content)["reason"] == "interrupted: a game is running"
    assert list(tmp_path.iterdir()) == []
