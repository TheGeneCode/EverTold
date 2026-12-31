"""Claim -> download -> transcribe -> answer, one job at a time.

Lease discipline: every claimed job ends in exactly one of `complete`, `fail`, or a deliberate
drop (the app answered 409, or it cannot be reached / was interrupted, so the job is left to
its lease and the app hands it out again once the lease expires). The downloaded recording is
always deleted. An operator stop (SIGTERM, Ctrl-C) never calls `fail`: that would burn one of
the recording's attempts for a restart that is not the recording's fault. A job stopped
because something else needs the graphics card (`EngineInterrupted`) does call `fail`: the
claim already spent the attempt, and `fail` frees the lease so the recording is offered
again at once.

Never logs the token or transcript text.
"""

from __future__ import annotations

import logging
import shutil
import tempfile
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import httpx
from genekit.backoff import backoff_seconds

from evertold_transcriber.client import AppClient, Job, LeaseLost, TranscriptionOff
from evertold_transcriber.config import WorkerConfig
from evertold_transcriber.engine import Engine, EngineInterrupted

log = logging.getLogger(__name__)

_REASON_MAX_CHARS = 500
_BACKOFF_BASE_SECONDS = 5.0
_BACKOFF_CAP_SECONDS = 300.0
#: While the app says transcription is off, poll this many times less often than when idle.
_OFF_IDLE_MULTIPLIER = 10

_OFF_MESSAGE = (
    "transcription is off on the server (switched off by the Steward, or no token configured there)"
)


@dataclass(frozen=True)
class Hooks:
    """What a home PC adds to the loop. The defaults are the server worker's behaviour."""

    #: Asked before every claim. A reason means "do not claim now": a claim spends one of the
    #: recording's attempts, so the PC must be ready first. Keep the texts constant: a change is
    #: logged.
    hold: Callable[[], str | None] = lambda: None
    #: Called when there is nothing to do now (empty queue, held, off, refused, unreachable).
    on_empty: Callable[[], None] = lambda: None
    #: None: a refused call ends the program. A number: stay and ask again after this long.
    refused_retry_seconds: float | None = None


def refused_message(exc: httpx.HTTPStatusError) -> str:
    """What to tell the operator when the app refuses a call for good."""
    status = exc.response.status_code
    if status == 401:
        return (
            "The app rejected the worker's token. Check that EVERTOLD_TRANSCRIBER_TOKEN "
            "matches the app's setting."
        )
    return f"The app answered HTTP {status} unexpectedly."


def is_transient(exc: BaseException) -> bool:
    """True when the app could not be reached or is overloaded: back off and retry later.

    429 counts too: it is the app's call-rate backstop telling the worker to slow down.
    """
    if isinstance(exc, httpx.TransportError):
        return True
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        return status >= 500 or status == 429
    return False


def _describe(exc: BaseException) -> str:
    if isinstance(exc, httpx.HTTPStatusError):
        return f"HTTP {exc.response.status_code}"
    return type(exc).__name__


def _work(client: AppClient, engine: Engine, job: Job, dest: Path) -> None:
    """Run one claimed job to `complete` or `fail`; LeaseLost and transient errors propagate."""
    log.info("Transcribing %s (%s, %d bytes)", job.attachment_id, job.mime, job.size_bytes)
    try:
        client.download(job, dest)
        result = engine.transcribe(dest)
        client.complete(job, result.text, result.duration_ms, engine.name)
    except LeaseLost:
        raise
    except EngineInterrupted as exc:
        # The claim already spent the attempt. `fail` frees the lease now; dropping the job would
        # keep the recording out of reach until the lease runs out.
        log.info("Stopped %s (%s); it will be offered again", job.attachment_id, exc)
        client.fail(job, f"interrupted: {exc}"[:_REASON_MAX_CHARS])
        return
    except Exception as exc:
        if is_transient(exc):
            # The app is unreachable, so `fail` would not get through either: leave the job to
            # its lease and let `run` back off.
            raise
        # Includes a 404 on the blob (the app's documented "answer with fail" case) and a
        # result the app rejected. A 404 here because the switch went off mid-job surfaces
        # from `fail` itself and is handled by `process_one`.
        reason = f"{type(exc).__name__}: {exc}"[:_REASON_MAX_CHARS]
        log.warning("Job %s failed; reporting it to the app: %s", job.attachment_id, reason)
        client.fail(job, reason)
        return
    log.info("Finished %s: %d characters", job.attachment_id, len(result.text))


def process_one(client: AppClient, engine: Engine, workdir: Path) -> bool:
    """Claim and handle at most one job. True if a job was claimed, False if none was waiting.

    Raises `TranscriptionOff` when the app says the feature is off (at claim, or mid-job),
    and transient httpx errors (see `is_transient`) for the caller to back off on.
    """
    job = client.claim()
    if job is None:
        return False
    # `.name` keeps a malformed id (one with a path separator) inside `workdir`.
    dest = workdir / Path(f"{job.attachment_id}.audio").name
    try:
        _work(client, engine, job, dest)
    except LeaseLost:
        log.info("Lease on %s expired or was taken over; dropping the job", job.attachment_id)
    except httpx.HTTPStatusError as exc:
        # The only 404 that escapes `_work` is from `fail`: the Steward switched transcription
        # off mid-job. The job is left to its lease.
        if exc.response.status_code == 404:
            raise TranscriptionOff from exc
        raise
    finally:
        dest.unlink(missing_ok=True)
    return True


def run(
    cfg: WorkerConfig,
    client: AppClient,
    engine: Engine,
    *,
    sleep: Callable[[float], None] | None = None,
    stop: threading.Event | None = None,
    hooks: Hooks | None = None,
    workdir: Path | None = None,
) -> None:
    """Work the queue until `stop` is set (or, with `cfg.once`, until it is empty).

    `sleep` defaults to waiting on `stop`, so a SIGTERM ends an idle or back-off pause at once
    instead of after up to five minutes. A job in progress always runs to its end first.
    Non-transient HTTP errors (e.g. 401, a wrong token) propagate to the caller, unless
    `hooks.refused_retry_seconds` is set. A given `workdir` is emptied first (a worker
    killed mid-job leaves a recording there) and removed on the way out.
    """
    stop_event = stop if stop is not None else threading.Event()

    def _wait_on_stop(seconds: float) -> None:
        stop_event.wait(seconds)

    pause = sleep if sleep is not None else _wait_on_stop
    failures = 0  # consecutive transient errors, zero-based for backoff_seconds
    hooks = hooks if hooks is not None else Hooks()
    held: str | None = None  # the last hold reason logged
    if workdir is None:
        workdir = Path(tempfile.mkdtemp(prefix="evertold-transcriber-"))
    else:
        shutil.rmtree(workdir, ignore_errors=True)
        # `exist_ok`: a leftover that could not be removed must not stop the worker for good.
        workdir.mkdir(parents=True, exist_ok=True)
    try:
        while not stop_event.is_set():
            reason = hooks.hold()
            if reason != held:
                if reason is None:
                    log.info("Asking for recordings again")
                else:
                    log.info("Not asking for recordings: %s", reason)
                held = reason
            if reason is not None:
                hooks.on_empty()
                pause(cfg.idle_seconds)
                continue
            try:
                handled = process_one(client, engine, workdir)
            except TranscriptionOff:
                failures = 0
                log.warning(_OFF_MESSAGE)
                if cfg.once:
                    return
                hooks.on_empty()
                pause(cfg.idle_seconds * _OFF_IDLE_MULTIPLIER)
                continue
            except (httpx.TransportError, httpx.HTTPStatusError) as exc:
                if not is_transient(exc):
                    # Only a status error can be non-transient here.
                    if hooks.refused_retry_seconds is None or not isinstance(
                        exc, httpx.HTTPStatusError
                    ):
                        raise
                    log.error(refused_message(exc))
                    hooks.on_empty()
                    pause(hooks.refused_retry_seconds)
                    continue
                delay = backoff_seconds(
                    failures, base=_BACKOFF_BASE_SECONDS, cap=_BACKOFF_CAP_SECONDS
                )
                failures += 1
                log.warning(
                    "Could not reach the app (%s); trying again in %.0f s", _describe(exc), delay
                )
                hooks.on_empty()
                pause(delay)
                continue

            failures = 0
            if not handled:
                if cfg.once:
                    log.info("Nothing left to transcribe; exiting (--once)")
                    return
                hooks.on_empty()
                pause(cfg.idle_seconds)
        log.info("Stop requested; exiting")
    except KeyboardInterrupt:
        # Mid-transcribe or mid-request: deliberately no `fail` (see module docstring).
        log.info("Interrupted; any job in progress is left to its lease")
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
