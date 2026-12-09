"""Entry point: `evertold-transcriber` / `python -m evertold_transcriber`."""

from __future__ import annotations

import logging
import os
import signal
import sys
import threading
from types import FrameType

import httpx

from evertold_transcriber.client import AppClient
from evertold_transcriber.config import load_config
from evertold_transcriber.engine import WhisperEngine
from evertold_transcriber.loop import run

log = logging.getLogger("evertold_transcriber")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    cfg = load_config(sys.argv[1:], os.environ)

    stop = threading.Event()

    def _on_sigterm(signum: int, frame: FrameType | None) -> None:
        # Only set the flag: logging from a signal handler can deadlock on the handler lock.
        # The current job finishes; `run` then returns and the process exits 0.
        stop.set()

    signal.signal(signal.SIGTERM, _on_sigterm)

    log.info("Loading Whisper model %s (device %s, %s)", cfg.model, cfg.device, cfg.compute_type)
    try:
        engine = WhisperEngine(cfg)
    except KeyboardInterrupt:
        return  # Ctrl-C while the model loads: nothing claimed yet, plain exit 0
    client = AppClient(cfg.base_url, cfg.token)
    log.info("Ready; asking %s for recordings to transcribe", cfg.base_url)
    try:
        run(cfg, client, engine, stop=stop)
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        if status == 401:
            raise SystemExit(
                "The app rejected the worker's token. Check that EVERTOLD_TRANSCRIBER_TOKEN "
                "matches the app's setting."
            ) from None
        raise SystemExit(f"The app answered HTTP {status} unexpectedly; stopping.") from None
    finally:
        client.close()


if __name__ == "__main__":
    main()
