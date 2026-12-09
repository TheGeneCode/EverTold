"""Run inside the built image: transcribe each clip with the real engine (see run.sh).

Prints the transcript, which the worker itself never does: these are committed fixtures.
`--telemetry-control` bypasses the telemetry kill switch, to prove trace.sh can see it.
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

from evertold_transcriber import engine as engine_module
from evertold_transcriber.config import load_config

_EXPECTED_WORD = "garden"
# onnxruntime 1.32 first tries to phone home ~12 s after process start (measured 2026-12-09).
_LINGER_SECONDS = 30


def main(args: list[str]) -> None:
    clips = [a for a in args if a != "--telemetry-control"]
    if not clips:
        raise SystemExit("usage: transcribe_smoke.py [--telemetry-control] CLIP...")
    if len(clips) != len(args):
        # Only safe with no network (run.sh uses --network none).
        engine_module.disable_vendor_telemetry = lambda: None
        os.environ.pop("ORT_DISABLE_TELEMETRY", None)
    # load_config requires app settings; nothing here contacts the app. The model name and
    # directory come from the image's own ENV, as in production.
    cfg = load_config(
        [],
        {
            **os.environ,
            "EVERTOLD_TRANSCRIBER_URL": "http://localhost:8000",
            "EVERTOLD_TRANSCRIBER_TOKEN": "x" * 32,
        },
    )
    if cfg.model_dir is None:
        raise SystemExit("The image no longer sets WHISPER_MODEL_DIR (baked-in model).")
    engine = engine_module.WhisperEngine(cfg)
    for clip in clips:
        result = engine.transcribe(Path(clip))
        print(f"{clip}: {result.duration_ms} ms: {result.text!r}")
        if not result.duration_ms or _EXPECTED_WORD not in result.text.lower():
            raise SystemExit(f"{clip}: expected a duration and the word {_EXPECTED_WORD!r}.")
    # The real worker is long-running; stay alive past the first telemetry upload.
    time.sleep(_LINGER_SECONDS)


if __name__ == "__main__":
    main(sys.argv[1:])
