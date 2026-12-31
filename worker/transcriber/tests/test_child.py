"""`ChildEngine` against a scripted pipe, plus one real spawn. Nothing here sleeps."""

from __future__ import annotations

import multiprocessing
import os
import sys
from collections.abc import Callable
from itertools import count
from multiprocessing.connection import Connection
from pathlib import Path
from typing import Any

import pytest
from conftest import TOKEN

from evertold_transcriber.child import ChildEngine, start_host
from evertold_transcriber.config import WorkerConfig
from evertold_transcriber.engine import EngineInterrupted, EngineUnavailable, Transcription

CFG = WorkerConfig(base_url="http://app:8000", token=TOKEN)

READY = ("ready", "faster-whisper/small/int8")


def _done(text: str) -> tuple[str, Transcription]:
    return ("done", Transcription(text, 1000))


class FakeConn:
    """Plays a script: each `recv` takes the next item, raising it if it is an exception."""

    def __init__(self, script: list[Any], poll_error: Exception | None = None) -> None:
        self.script = script
        self.poll_error = poll_error
        self.sent: list[str] = []

    def poll(self, timeout: float) -> bool:
        if not self.script and self.poll_error is not None:
            raise self.poll_error
        return bool(self.script)

    def recv(self) -> Any:  # noqa: ANN401
        item = self.script.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item

    def send(self, obj: str) -> None:
        self.sent.append(obj)


class FakeHost:
    def __init__(self, script: list[Any], poll_error: Exception | None = None) -> None:
        self.conn = FakeConn(script, poll_error)
        self.killed = False
        self.died = False  # ended by itself, not by us

    def is_alive(self) -> bool:
        return not (self.killed or self.died)

    def kill(self) -> None:
        self.killed = True


def _fast_clock() -> Callable[[], float]:
    """Each look is 1000 s later, so a wait that never ends hits the job limit, not the suite."""
    ticks = count(step=1000)
    return lambda: float(next(ticks))


def _starter(*hosts: FakeHost) -> tuple[Callable[[WorkerConfig], Any], list[FakeHost]]:
    queue = list(hosts)
    started: list[FakeHost] = []

    def _start(cfg: WorkerConfig) -> Any:  # noqa: ANN401
        started.append(queue.pop(0))
        return started[-1]

    return _start, started


def test_child_transcribes_and_reuses_the_process() -> None:
    start, started = _starter(FakeHost([READY, _done("one"), _done("two")]))
    engine = ChildEngine(CFG, must_yield=lambda: None, start=start)

    assert engine.transcribe(Path("a")).text == "one"
    assert engine.transcribe(Path("b")).text == "two"

    assert len(started) == 1
    assert started[0].conn.sent == ["a", "b"]
    assert engine.loaded
    assert engine.name == "faster-whisper/small/int8"


def test_child_yields_during_a_job() -> None:
    reasons = [None, "a game is running"]
    start, started = _starter(FakeHost([READY, _done("late")]))
    engine = ChildEngine(CFG, must_yield=lambda: reasons.pop(0), start=start)

    with pytest.raises(EngineInterrupted, match="a game is running"):
        engine.transcribe(Path("a"))

    assert started[0].killed
    assert not engine.loaded


@pytest.mark.parametrize(
    "dying",
    [
        FakeHost([READY, EOFError()]),
        FakeHost([READY], poll_error=OSError("broken pipe")),
    ],
    ids=["recv-eof", "poll-oserror"],
)
def test_child_crash_mid_job_is_a_job_error(dying: FakeHost) -> None:
    start, started = _starter(dying, FakeHost([READY, _done("again")]))
    engine = ChildEngine(CFG, must_yield=lambda: None, start=start)

    with pytest.raises(RuntimeError, match="stopped unexpectedly"):
        engine.transcribe(Path("a"))

    assert dying.killed
    assert engine.transcribe(Path("b")).text == "again"
    assert len(started) == 2


def test_child_load_failure_holds_claims_then_retries() -> None:
    now = [0.0]
    start, started = _starter(FakeHost([("unavailable", "no driver")]), FakeHost([READY]))
    engine = ChildEngine(CFG, must_yield=lambda: None, start=start, clock=lambda: now[0])

    with pytest.raises(EngineUnavailable, match="no driver"):
        engine.transcribe(Path("a"))

    assert started[0].killed
    assert engine.hold_reason() == "the speech model does not start"
    now[0] = 899.0
    assert engine.hold_reason() == "the speech model does not start"
    assert len(started) == 1

    now[0] = 900.0
    assert engine.hold_reason() is None
    assert len(started) == 2


def test_child_never_receives_the_token(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[WorkerConfig] = []

    class FakeProcess:
        def __init__(self, *, args: tuple[Any, WorkerConfig], **kwargs: object) -> None:
            seen.append(args[1])

        def start(self) -> None:
            pass

    class FakeEnd:
        def close(self) -> None:
            pass

    class FakeContext:
        Process = FakeProcess

        def Pipe(self) -> tuple[FakeEnd, FakeEnd]:  # noqa: N802
            return FakeEnd(), FakeEnd()

    monkeypatch.setattr(multiprocessing, "get_context", lambda method: FakeContext())

    start_host(CFG)

    assert seen[0].token == ""
    assert seen[0].base_url == ""
    assert seen[0].model == CFG.model


def _fake_host(conn: Connection, cfg: WorkerConfig) -> None:
    conn.send(READY)
    conn.send(("done", Transcription(conn.recv(), 1)))
    conn.recv()  # stay alive until killed


def test_real_child_process_round_trip() -> None:
    host = start_host(CFG, target=_fake_host)
    try:
        assert host.conn.poll(60)
        assert host.conn.recv() == READY
        host.conn.send("clip.webm")
        assert host.conn.poll(60)
        assert host.conn.recv() == ("done", Transcription("clip.webm", 1))
    finally:
        host.kill()

    assert not host.process.is_alive()


@pytest.mark.parametrize("start_fails", [False, True], ids=["started", "start-raised"])
def test_start_host_hides_app_details_only_while_starting(
    monkeypatch: pytest.MonkeyPatch, start_fails: bool
) -> None:
    app_env = {"EVERTOLD_TRANSCRIBER_TOKEN": TOKEN, "EVERTOLD_TRANSCRIBER_URL": CFG.base_url}
    for key, value in app_env.items():
        monkeypatch.setenv(key, value)
    argv = ["worker", "--token", TOKEN]
    monkeypatch.setattr(sys, "argv", argv)
    seen: list[tuple[set[str], list[str]]] = []

    class FakeProcess:
        def __init__(self, **kwargs: object) -> None:
            pass

        def start(self) -> None:
            seen.append((app_env.keys() & os.environ.keys(), list(sys.argv)))
            if start_fails:
                raise OSError("no more processes")

    class FakeEnd:
        def close(self) -> None:
            pass

    class FakeContext:
        Process = FakeProcess

        def Pipe(self) -> tuple[FakeEnd, FakeEnd]:  # noqa: N802
            return FakeEnd(), FakeEnd()

    monkeypatch.setattr(multiprocessing, "get_context", lambda method: FakeContext())

    if start_fails:
        with pytest.raises(OSError, match="no more processes"):
            start_host(CFG)
    else:
        start_host(CFG)

    assert seen == [(set(), ["worker"])]
    assert {key: os.environ.get(key) for key in app_env} == app_env
    assert sys.argv == argv


@pytest.mark.parametrize(
    ("script", "error"),
    [([READY], RuntimeError), ([], EngineUnavailable)],
    ids=["mid-job", "at-startup"],
)
def test_child_dead_without_eof_is_noticed(script: list[Any], error: type[Exception]) -> None:
    dead = FakeHost(list(script))
    dead.died = True
    start, _ = _starter(dead)
    engine = ChildEngine(CFG, must_yield=lambda: None, start=start, clock=_fast_clock())

    with pytest.raises(error, match="stopped unexpectedly"):
        engine.transcribe(Path("a"))

    assert not engine.loaded


def test_child_answer_sent_just_before_exit_is_still_read() -> None:
    host = FakeHost([READY])

    class LateConn(FakeConn):
        def poll(self, timeout: float) -> bool:
            if timeout and not self.script and self.sent:
                # Nothing yet; the child then answers and exits before the next look.
                self.script.append(_done("last words"))
                host.died = True
                return False
            return bool(self.script)

    host.conn = LateConn([READY])
    start, _ = _starter(host)
    engine = ChildEngine(CFG, must_yield=lambda: None, start=start, clock=_fast_clock())

    assert engine.transcribe(Path("a")).text == "last words"


def test_child_is_ended_when_must_yield_raises() -> None:
    def _must_yield() -> str | None:
        if started[0].conn.sent:
            raise OSError("probe failed")
        return None

    start, started = _starter(FakeHost([READY, _done("stale")]))
    engine = ChildEngine(CFG, must_yield=_must_yield, start=start)

    with pytest.raises(OSError, match="probe failed"):
        engine.transcribe(Path("a"))

    assert started[0].killed
    assert not engine.loaded


def test_child_error_reply_ends_the_process() -> None:
    start, started = _starter(
        FakeHost([READY, ("error", "ValueError: bad audio")]), FakeHost([READY, _done("next")])
    )
    engine = ChildEngine(CFG, must_yield=lambda: None, start=start)

    with pytest.raises(RuntimeError, match="bad audio"):
        engine.transcribe(Path("a"))

    assert started[0].killed
    assert engine.hold_reason() is None
    assert engine.transcribe(Path("b")).text == "next"


def test_child_that_died_while_idle_is_replaced() -> None:
    start, started = _starter(FakeHost([READY, _done("one")]), FakeHost([READY, _done("two")]))
    engine = ChildEngine(CFG, must_yield=lambda: None, start=start)
    engine.transcribe(Path("a"))
    started[0].died = True

    assert engine.transcribe(Path("b")).text == "two"

    assert started[0].conn.sent == ["a"]


@pytest.mark.parametrize("failure", ["start-raises", "never-ready"])
def test_child_start_failure_holds_claims(failure: str) -> None:
    silent = FakeHost([])

    def _start(cfg: WorkerConfig) -> Any:  # noqa: ANN401
        if failure == "start-raises":
            raise OSError("no more processes")
        return silent

    engine = ChildEngine(CFG, must_yield=lambda: None, start=_start, clock=_fast_clock())

    with pytest.raises(EngineUnavailable):
        engine.transcribe(Path("a"))

    assert not engine.loaded
    assert silent.killed is (failure == "never-ready")
    assert engine.hold_reason() == "the speech model does not start"


def test_child_yield_during_startup_is_not_a_start_failure() -> None:
    reasons = ["a game is running"]
    start, started = _starter(FakeHost([READY]), FakeHost([READY, _done("ok")]))
    engine = ChildEngine(CFG, must_yield=lambda: reasons.pop() if reasons else None, start=start)

    with pytest.raises(EngineInterrupted):
        engine.transcribe(Path("a"))

    assert started[0].killed
    assert engine.hold_reason() is None
    assert engine.transcribe(Path("b")).text == "ok"


def test_child_error_reply_is_checked_before_the_next_claim() -> None:
    start, started = _starter(
        FakeHost([READY, ("error", "card lost")]), FakeHost([("unavailable", "no card")])
    )
    engine = ChildEngine(CFG, must_yield=lambda: None, start=start)

    with pytest.raises(RuntimeError, match="card lost"):
        engine.transcribe(Path("a"))

    assert engine.hold_reason() == "the speech model does not start"
    assert len(started) == 2
