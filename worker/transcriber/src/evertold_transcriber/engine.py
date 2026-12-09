"""Speech-to-text engines. The loop only sees the `Engine` protocol, so tests use a fake.

Never logs transcript text.
"""

from __future__ import annotations

import os
from collections.abc import MutableMapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from faster_whisper import WhisperModel

    from evertold_transcriber.config import WorkerConfig


@dataclass(frozen=True)
class Transcription:
    text: str
    duration_ms: int | None


class Engine(Protocol):
    #: Label sent with each result, e.g. "faster-whisper/small/int8".
    name: str

    def transcribe(self, path: Path) -> Transcription: ...


def disable_vendor_telemetry(env: MutableMapping[str, str] = os.environ) -> None:
    """Switch off third-party telemetry before the engine libraries load.

    onnxruntime (faster-whisper's VAD) ships a Microsoft 1DS telemetry client that, by default,
    connects to mobile.events.data.microsoft.com during a transcription (packet capture,
    2026-12-09, onnxruntime 1.32). Audio and words never leave the family's machines, so this is
    forced on — not a default a stray `ORT_DISABLE_TELEMETRY=0` could undo.

    >>> env = {"ORT_DISABLE_TELEMETRY": "0"}
    >>> disable_vendor_telemetry(env)
    >>> env["ORT_DISABLE_TELEMETRY"]
    '1'
    """
    env["ORT_DISABLE_TELEMETRY"] = "1"


class WhisperEngine:
    """faster-whisper, loaded once at start-up (the model load is the slow part)."""

    name: str

    def __init__(self, cfg: WorkerConfig) -> None:
        # Before the import: onnxruntime reads the switch when it initialises.
        disable_vendor_telemetry()
        # Lazy: faster-whisper is the optional `engine` extra, so the unit tests and
        # `--help` work without the heavy wheels installed.
        try:
            from faster_whisper import WhisperModel
        except ImportError:
            raise SystemExit(
                "faster-whisper is not installed. Install the worker with the `engine` extra "
                "(e.g. `uv sync --extra engine`)."
            ) from None

        self._language = cfg.language
        # A model directory means "use what is on disk": the image bakes the model in at build
        # time, so the running sidecar never reaches out to download one.
        self._model: WhisperModel = WhisperModel(
            cfg.model,
            device=cfg.device,
            compute_type=cfg.compute_type,
            cpu_threads=cfg.cpu_threads,
            download_root=cfg.model_dir,
            local_files_only=cfg.model_dir is not None,
        )
        self.name = f"faster-whisper/{cfg.model}/{cfg.compute_type}"

    def transcribe(self, path: Path) -> Transcription:
        segments, info = self._model.transcribe(
            str(path), language=self._language, vad_filter=True, beam_size=5
        )
        # `segments` is a lazy generator: joining it is what actually runs the model.
        text = " ".join(s.text.strip() for s in segments if s.text.strip())
        duration_ms = round(info.duration * 1000) if info.duration else None
        return Transcription(text=text, duration_ms=duration_ms)
