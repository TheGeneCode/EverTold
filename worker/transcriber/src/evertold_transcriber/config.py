"""Worker configuration: environment variables, overridden by CLI flags."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from importlib.metadata import version
from urllib.parse import urlparse

_MIN_TOKEN_CHARS = 32
_PLAIN_HTTP_OK_HOSTS = frozenset({"app", "localhost", "127.0.0.1"})


@dataclass(frozen=True)
class WorkerConfig:
    base_url: str  # EVERTOLD_TRANSCRIBER_URL, e.g. http://app:8000 or https://family.example
    token: str  # EVERTOLD_TRANSCRIBER_TOKEN (>= 32 chars)
    model: str = "small"  # WHISPER_MODEL
    device: str = "cpu"  # WHISPER_DEVICE: cpu | cuda | auto
    compute_type: str = "int8"  # WHISPER_COMPUTE_TYPE
    cpu_threads: int = 0  # WHISPER_CPU_THREADS (0 = library default)
    model_dir: str | None = None  # WHISPER_MODEL_DIR
    language: str | None = "en"  # WHISPER_LANGUAGE; "" -> None (auto-detect)
    idle_seconds: float = 30.0  # TRANSCRIBER_IDLE_SECONDS
    once: bool = False  # --once: drain the queue then exit (desktop batch)
    #: TRANSCRIBER_BUSY_PERCENT, home PC only: graphics load (utilisation x clock share) at which
    #: the worker waits. Measured on an RTX 3070, 2026-12-30: idle desktop 3-4, transcribing 21-74.
    busy_percent: float = 15.0


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="evertold-transcriber",
        description="Pull recordings from an Evertold app, transcribe locally, post words back.",
        epilog=("The token is never a flag: setup asks for it, or set EVERTOLD_TRANSCRIBER_TOKEN."),
    )
    p.add_argument(
        "command",
        nargs="?",
        choices=("run", "setup", "check"),
        default="run",
        help="run (default): transcribe; setup: save this PC's settings; check: test them",
    )
    p.add_argument("--if-needed", action="store_true", help="setup: ask only if nothing is saved")
    p.add_argument("--version", action="version", version=version("evertold-transcriber"))
    p.add_argument("--url", help="app base URL (env EVERTOLD_TRANSCRIBER_URL)")
    p.add_argument("--model", help="Whisper model name (env WHISPER_MODEL)")
    p.add_argument("--device", help="cpu | cuda | auto (env WHISPER_DEVICE)")
    p.add_argument("--compute-type", help="int8 | float16 | ... (env WHISPER_COMPUTE_TYPE)")
    p.add_argument("--model-dir", help="local model directory (env WHISPER_MODEL_DIR)")
    p.add_argument("--once", action="store_true", help="drain the queue, then exit")
    return p


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    """The command line. No command word means `run`.

    >>> parse_args(["--once"]).command
    'run'
    """
    return _parser().parse_args(list(argv))


def _int(env: Mapping[str, str], key: str, default: int) -> int:
    raw = env.get(key, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        raise SystemExit(f"{key} must be a whole number, got {raw!r}.") from None


def _float(env: Mapping[str, str], key: str, default: float) -> float:
    raw = env.get(key, "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        raise SystemExit(f"{key} must be a number, got {raw!r}.") from None


def load_config(argv: Sequence[str], env: Mapping[str, str]) -> WorkerConfig:
    """Build a config from `env`, with CLI flags in `argv` winning.

    >>> cfg = load_config(["--model", "large-v3"], {
    ...     "EVERTOLD_TRANSCRIBER_URL": "http://app:8000",
    ...     "EVERTOLD_TRANSCRIBER_TOKEN": "x" * 32,
    ...     "WHISPER_MODEL": "small",
    ... })
    >>> cfg.model
    'large-v3'
    """
    args = parse_args(argv)

    base_url = (args.url or env.get("EVERTOLD_TRANSCRIBER_URL", "")).strip().rstrip("/")
    if not base_url:
        raise SystemExit("Set EVERTOLD_TRANSCRIBER_URL (or pass --url) to the app's address.")
    if not base_url.startswith(("http://", "https://")):
        raise SystemExit("The app URL must start with http:// or https://.")

    token = env.get("EVERTOLD_TRANSCRIBER_TOKEN", "").strip()
    if len(token) < _MIN_TOKEN_CHARS:
        raise SystemExit(
            f"EVERTOLD_TRANSCRIBER_TOKEN must be set to at least {_MIN_TOKEN_CHARS} characters."
        )

    # A header cannot carry anything else, and the HTTP library's error would quote the
    # offending character into the log.
    if not (token.isascii() and token.isprintable()):
        raise SystemExit(
            "EVERTOLD_TRANSCRIBER_TOKEN may hold only plain letters, digits and symbols, "
            "on one line."
        )

    try:
        parsed = urlparse(base_url)
    except ValueError:  # an unclosed "[", for one
        raise SystemExit("The app URL is not a valid address.") from None
    if parsed.scheme == "http" and parsed.hostname not in _PLAIN_HTTP_OK_HOSTS:
        print(
            f"warning: {base_url} is plain http; the token and recordings cross the network "
            "unencrypted. Use https unless this is a trusted link.",
            file=sys.stderr,
        )

    language_raw = env.get("WHISPER_LANGUAGE")
    language = "en" if language_raw is None else (language_raw.strip() or None)
    model_dir = args.model_dir or env.get("WHISPER_MODEL_DIR", "").strip() or None

    busy_percent = _float(env, "TRANSCRIBER_BUSY_PERCENT", 15.0)
    if not 1 <= busy_percent <= 100:  # `nan` fails both comparisons
        raise SystemExit("TRANSCRIBER_BUSY_PERCENT must be between 1 and 100.")

    return WorkerConfig(
        base_url=base_url,
        token=token,
        model=args.model or env.get("WHISPER_MODEL", "").strip() or "small",
        device=args.device or env.get("WHISPER_DEVICE", "").strip() or "cpu",
        compute_type=args.compute_type or env.get("WHISPER_COMPUTE_TYPE", "").strip() or "int8",
        cpu_threads=_int(env, "WHISPER_CPU_THREADS", 0),
        model_dir=model_dir,
        language=language,
        idle_seconds=_float(env, "TRANSCRIBER_IDLE_SECONDS", 30.0),
        once=args.once,
        busy_percent=busy_percent,
    )
