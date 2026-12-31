"""The speech model in a second process, for a PC that needs its graphics card back.

Unloading a model inside one process leaves graphics memory behind; ending a process returns all
of it at once, even mid-job. `ChildEngine` satisfies the `Engine` protocol, so the loop does not
know where the model runs.

The child never gets the app's address or token. Never logs transcript text or the token.
"""

from __future__ import annotations

import logging
import multiprocessing
import os
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, replace
from multiprocessing.connection import Connection
from multiprocessing.process import BaseProcess
from pathlib import Path
from typing import Any

from evertold_transcriber.config import WorkerConfig
from evertold_transcriber.engine import (
    EngineInterrupted,
    EngineUnavailable,
    Transcription,
    WhisperEngine,
)
from evertold_transcriber.windows import lower_priority

log = logging.getLogger(__name__)

#: ("ready", name) | ("unavailable", why) | ("done", Transcription) | ("error", why)
Message = tuple[str, Any]

_POLL_SECONDS = 1.0
_KILL_WAIT_SECONDS = 5.0
_RETRY_START_SECONDS = 900.0
_JOB_LIMIT_SECONDS = 3600.0  # the server's default lease; a later answer would be refused anyway

#: Constant: the loop logs a hold reason only when it changes.
_DOES_NOT_START = "the speech model does not start"

_APP_ENV_KEYS = ("EVERTOLD_TRANSCRIBER_TOKEN", "EVERTOLD_TRANSCRIBER_URL")


class _HostLost(Exception):
    """The child process died or stopped answering."""


def _exit_with_parent() -> None:
    """Killing the parent does not kill the child, so the child watches for it."""
    parent = multiprocessing.parent_process()
    if parent is not None:
        parent.join()
        os._exit(1)


def host(conn: Connection, cfg: WorkerConfig) -> None:
    """Child process: load the model, say so, then transcribe each path sent until the pipe
    closes."""
    lower_priority()
    threading.Thread(target=_exit_with_parent, daemon=True).start()
    # The same card NVML calls number 0; CUDA's default order is "fastest first".
    os.environ["CUDA_DEVICE_ORDER"] = "PCI_BUS_ID"
    with suppress(EOFError, OSError):  # the pipe closed: the parent is done with this process
        try:
            engine = WhisperEngine(cfg)
            engine.warm_up()
        except (Exception, SystemExit) as exc:  # SystemExit: the engine extra is not installed
            conn.send(("unavailable", f"{type(exc).__name__}: {exc}"))
            return
        conn.send(("ready", engine.name))
        while True:
            path = conn.recv()
            try:
                message: Message = ("done", engine.transcribe(Path(path)))
            except Exception as exc:
                message = ("error", f"{type(exc).__name__}: {exc}")
            conn.send(message)


@dataclass(frozen=True)
class HostProcess:
    process: BaseProcess
    conn: Connection

    def is_alive(self) -> bool:
        return self.process.is_alive()

    def kill(self) -> None:
        """End the child now, even mid-inference. Never raises `OSError`: callers use this while
        handling another error, which must not be replaced."""
        try:
            self.process.kill()
            self.process.join(_KILL_WAIT_SECONDS)
            if self.is_alive():
                log.error("The transcription process %s did not end", self.process.pid)
        except OSError as exc:
            log.error("Could not end the transcription process: %s", exc)
        finally:
            # A child that survived the kill leaves by itself once its pipe is closed.
            self.conn.close()


@contextmanager
def _app_details_hidden() -> Iterator[None]:
    """A spawned process inherits the environment and `sys.argv`; keep the app's token and
    address out of both while one starts."""
    argv = sys.argv
    hidden = {key: os.environ.pop(key) for key in _APP_ENV_KEYS if key in os.environ}
    sys.argv = argv[:1]
    try:
        yield
    finally:
        sys.argv = argv
        os.environ.update(hidden)


def start_host(
    cfg: WorkerConfig, target: Callable[[Connection, WorkerConfig], None] = host
) -> HostProcess:
    ctx = multiprocessing.get_context("spawn")
    ours, theirs = ctx.Pipe()
    # The child never talks to the app, so it never gets the token.
    child_cfg = replace(cfg, token="", base_url="")
    process = ctx.Process(target=target, args=(theirs, child_cfg), daemon=True)
    try:
        with _app_details_hidden():
            process.start()
    except BaseException:
        ours.close()
        raise
    finally:
        theirs.close()  # while this copy is open, the child's death is not seen as EOF
    return HostProcess(process, ours)


def _next_message(host: HostProcess) -> Message | None:
    """Wait up to `_POLL_SECONDS` for a message; `_HostLost` when the child is gone."""
    try:
        if host.conn.poll(_POLL_SECONDS):
            return host.conn.recv()
        # On Windows, a child that dies before it has unpickled its arguments never takes its pipe
        # handle, which then stays open in this process: no EOF, ever. So ask the process as well.
        # The second poll: it may have sent a last message between the two calls.
        if host.is_alive() or host.conn.poll(0):
            return None
    except (EOFError, OSError):
        pass
    raise _HostLost("the transcription process stopped unexpectedly")


class ChildEngine:
    """An `Engine` whose model lives in a child process, started on first use.

    Not thread-safe: call every method from the thread that runs the loop.
    """

    name: str

    def __init__(
        self,
        cfg: WorkerConfig,
        *,
        must_yield: Callable[[], str | None],
        start: Callable[[WorkerConfig], HostProcess] = start_host,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.name = f"faster-whisper/{cfg.model}/{cfg.compute_type}"  # as WhisperEngine's
        self._cfg = cfg
        self._must_yield = must_yield
        self._start = start
        self._clock = clock
        self._host: HostProcess | None = None
        self._unavailable: str | None = None  # why the engine is in doubt; a start clears it
        self._retry_at = 0.0

    @property
    def loaded(self) -> bool:
        return self._host is not None

    def release(self) -> None:
        """End the child, which frees all its graphics memory. Safe to call repeatedly."""
        host, self._host = self._host, None
        if host is not None:
            host.kill()

    def hold_reason(self) -> str | None:
        """Why no recording should be claimed now, or None.

        After a failed start this holds every claim and tries the start again now and then, so a
        broken driver costs one recording one attempt, not every recording all of them.
        """
        if self._unavailable is None:
            return None
        if self._clock() < self._retry_at:
            return _DOES_NOT_START
        try:
            self._ensure_started()
        except EngineUnavailable:
            return _DOES_NOT_START
        except EngineInterrupted as exc:
            return str(exc)
        return None

    def transcribe(self, path: Path) -> Transcription:
        host = self._ensure_started()
        try:
            self._send(host, path)
            kind, payload = self._receive(host)
        except _HostLost as exc:
            raise RuntimeError(str(exc)) from None
        if kind == "done":
            return payload
        # The recording or the graphics card may be at fault. A fresh process tells: its warm-up
        # fails on a broken card. Marked as due now, so `hold_reason` runs it before the next claim.
        self.release()
        self._unavailable, self._retry_at = payload, self._clock()
        raise RuntimeError(payload)

    def _send(self, host: HostProcess, path: Path) -> None:
        try:
            host.conn.send(str(path))
        except OSError:
            self.release()
            raise _HostLost("the transcription process stopped unexpectedly") from None

    def _receive(self, host: HostProcess) -> Message:
        """The child's next message. On any exception the child is ended first."""
        deadline = self._clock() + _JOB_LIMIT_SECONDS
        try:
            while True:
                reason = self._must_yield()
                if reason is not None:
                    raise EngineInterrupted(reason)
                if self._clock() >= deadline:
                    raise _HostLost("the transcription process took too long to answer")
                message = _next_message(host)
                if message is not None:
                    return message
        except BaseException:
            # A child left running would still answer, and that answer would be read as the words
            # of the next recording.
            self.release()
            raise

    def _ensure_started(self) -> HostProcess:
        if self._host is not None:
            if self._host.is_alive():
                return self._host
            self.release()  # it died while idle: no reason to fail a recording for that
        try:
            self._host = self._start(self._cfg)
        except Exception as exc:
            raise self._mark_unavailable(f"{type(exc).__name__}: {exc}") from exc
        started = self._host
        try:
            kind, payload = self._receive(started)
        except _HostLost as exc:
            raise self._mark_unavailable(str(exc)) from None
        if kind != "ready":
            raise self._mark_unavailable(str(payload))
        self._unavailable = None
        return started

    def _mark_unavailable(self, why: str) -> EngineUnavailable:
        self.release()
        self._unavailable = why
        self._retry_at = self._clock() + _RETRY_START_SECONDS
        log.error(
            "The speech model does not start: %s. Trying again in %.0f minutes",
            why,
            _RETRY_START_SECONDS / 60,
        )
        return EngineUnavailable(why)
