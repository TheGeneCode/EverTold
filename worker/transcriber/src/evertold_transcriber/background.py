"""Entry point of the home-PC program: `evertold-transcriberw`, which has no window.

There is no console, and `sys.stderr` may be None: nothing here may print, and every ending must
reach the log file. Never logs the token or transcript text.
"""

from __future__ import annotations

import io
import logging
import os
import threading
from contextlib import closing, redirect_stderr
from importlib.metadata import version
from pathlib import Path

from genekit.logging import configure_logging

from evertold_transcriber.child import ChildEngine
from evertold_transcriber.client import AppClient
from evertold_transcriber.config import WorkerConfig, load_config
from evertold_transcriber.gate import Gate
from evertold_transcriber.loop import Hooks, run
from evertold_transcriber.models import needed_mib
from evertold_transcriber.saved import home_dir, load_saved

log = logging.getLogger(__name__)

_LOG_BYTES = 1_000_000
_LOG_BACKUPS = 3
_REFUSED_RETRY_SECONDS = 3600.0  # the server allows 20 wrong tokens an hour
_CRASH_RETRY_SECONDS = 300.0


def serve(cfg: WorkerConfig, home: Path, stop: threading.Event) -> None:
    """Work the queue until `stop`; an unexpected error is logged and the loop starts again."""
    gate = Gate(needed_mib(cfg.model, cfg.compute_type), busy_percent=cfg.busy_percent)
    engine = ChildEngine(cfg, must_yield=gate.must_yield)

    def hold() -> str | None:
        # Between two jobs our own model fills the card, so load and room say nothing then.
        busy = gate.may_continue() if engine.loaded else gate.may_start()
        # Last: `hold_reason` may load the model, which needs a free PC.
        return busy or engine.hold_reason()

    hooks = Hooks(hold=hold, on_empty=engine.release, refused_retry_seconds=_REFUSED_RETRY_SECONDS)
    try:
        while not stop.is_set():
            try:
                with closing(AppClient(cfg.base_url, cfg.token)) as client:
                    run(cfg, client, engine, stop=stop, hooks=hooks, workdir=home / "work")
            except Exception:
                log.exception("Unexpected error; starting again in %.0f s", _CRASH_RETRY_SECONDS)
                engine.release()  # not after the wait: the card must be free during it
                stop.wait(_CRASH_RETRY_SECONDS)
    finally:
        engine.release()


def _load(home: Path) -> WorkerConfig:
    """The saved settings, overridden by the environment. `load_config` warns on stderr, which
    nobody sees here: what it says goes to the log."""
    said = io.StringIO()
    try:
        with redirect_stderr(said):
            return load_config([], {**load_saved(home), **os.environ})
    finally:
        if text := said.getvalue().strip():
            log.warning("%s", text)


def _start(home: Path) -> None:
    cfg = _load(home)
    log.info(
        "Evertold transcriber %s for %s: model %s (%s), waits from %g %% graphics load",
        version("evertold-transcriber"),
        cfg.base_url,
        cfg.model,
        cfg.compute_type,
        cfg.busy_percent,
    )
    serve(cfg, home, threading.Event())


def main() -> None:
    home = home_dir(os.environ)
    if home is None:
        raise SystemExit(1)  # not Windows: there is no place for a log either
    try:
        # Both limits: without them genekit keeps one file that grows for ever.
        configure_logging(
            "INFO",
            console="none",
            log_file=home / "logs" / "worker.log",
            rotate_bytes=_LOG_BYTES,
            backup_count=_LOG_BACKUPS,
        )
    except OSError:
        raise SystemExit(1) from None  # the log itself cannot be opened: nowhere to say so
    logging.getLogger("httpx").setLevel(logging.WARNING)  # else one line per request, 2,880 a day
    try:
        _start(home)
    except SystemExit as exc:
        log.error("Stopped: %s", exc)
        raise SystemExit(1) from None
    except Exception:
        log.exception("Stopped by an unexpected error")
        raise SystemExit(1) from None
