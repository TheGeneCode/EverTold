"""Speech-to-text engines. The loop only sees the `Engine` protocol, so tests use a fake.

Never logs transcript text.
"""

from __future__ import annotations

import importlib.util
import os
import sys
from collections.abc import MutableMapping, Sequence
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


class EngineInterrupted(Exception):
    """Something else needs the graphics card: the job was stopped, not failed by the recording."""


class EngineUnavailable(Exception):
    """The model could not be started at all. No recording is to blame."""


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


def cuda_library_dirs() -> list[Path]:
    """Folders of the pip-installed cuBLAS (the `cuda` extra); empty when it is not installed."""
    spec = importlib.util.find_spec("nvidia")
    if spec is None or spec.submodule_search_locations is None:
        return []
    candidates = [Path(root) / "cublas" / "bin" for root in spec.submodule_search_locations]
    return [path for path in candidates if path.is_dir()]


def add_cuda_libraries_to_path(
    dirs: Sequence[Path], env: MutableMapping[str, str] = os.environ
) -> None:
    """Put cuBLAS first on PATH. CTranslate2 finds it there only; `os.add_dll_directory` is not
    enough. Must run before the first inference."""
    current = env.get("PATH", "").split(os.pathsep)
    new = [str(path) for path in dirs if str(path) not in current]
    env["PATH"] = os.pathsep.join([*new, *current])


class WhisperEngine:
    """faster-whisper, loaded once at start-up (the model load is the slow part)."""

    name: str

    def __init__(self, cfg: WorkerConfig) -> None:
        # Before the import: onnxruntime reads the switch when it initialises.
        disable_vendor_telemetry()
        if sys.platform == "win32" and cfg.device != "cpu":
            add_cuda_libraries_to_path(cuda_library_dirs())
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

    def warm_up(self) -> None:
        """Transcribe one second of silence. A missing CUDA library does not stop the model from
        loading; it fails here, before a recording is at stake."""
        import numpy as np

        silence = np.zeros(16_000, dtype=np.float32)
        segments, _ = self._model.transcribe(silence, language="en", beam_size=1)
        list(segments)  # lazy generator: this is what runs the model

    def transcribe(self, path: Path) -> Transcription:
        segments, info = self._model.transcribe(
            str(path), language=self._language, vad_filter=True, beam_size=5
        )
        # `segments` is a lazy generator: joining it is what actually runs the model.
        text = " ".join(s.text.strip() for s in segments if s.text.strip())
        duration_ms = round(info.duration * 1000) if info.duration else None
        return Transcription(text=text, duration_ms=duration_ms)
