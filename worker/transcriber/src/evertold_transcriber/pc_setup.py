"""`setup` and `check`: the two commands a person runs on a home PC.

The background program can only write to a log, so a wrong address or token has to be caught
here, while somebody is looking. The token is never printed.
"""

from __future__ import annotations

import argparse
import getpass
import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from evertold_transcriber import windows
from evertold_transcriber.client import Probe, probe_server
from evertold_transcriber.config import WorkerConfig, load_config
from evertold_transcriber.engine import WhisperEngine, disable_vendor_telemetry
from evertold_transcriber.gate import BUSY, Gate
from evertold_transcriber.models import Unfit, choose_model, needed_mib
from evertold_transcriber.saved import TOKEN_KEY, home_dir, load_saved, save

_URL_KEY = "EVERTOLD_TRANSCRIBER_URL"
_ROUNDS = 3

WINDOWS_ONLY = (
    "Saved settings are for Windows only. Here, set EVERTOLD_TRANSCRIBER_URL and "
    "EVERTOLD_TRANSCRIBER_TOKEN, then start the program without a command."
)
NO_CARD = (
    "This needs an NVIDIA graphics card with a current driver. If this PC has one, update the "
    "driver and run setup again."
)
TOO_OLD = "This graphics card is too old for it (GTX 9-series and older)."
TOO_SMALL = (
    "This graphics card has {gb} GB of memory; it takes 4 GB, or 6 GB on a GTX 10-series card."
)
ALTERNATIVES = (
    "Your server can do it instead if it has 2 processor cores and 1.5 GB of memory to spare. "
    'If not, leave it off: people can still record their answers. "Choose where it runs" in '
    "docs/ops/TRANSCRIPTION.md compares the ways."
)
ASK_ADDRESS = "Address of your Evertold, like https://family.example{keep}: "
KEEP_ADDRESS = " (press Enter to keep {url})"
ASK_TOKEN = "Transcriber token (nothing shows while you paste it){keep}: "
KEEP_TOKEN = " (press Enter to keep the saved one)"
PASTE_HINT = (
    "That paste did not arrive: some windows do not paste with Ctrl+V here. Paste with a right "
    "click instead."
)
CHECKING = "Checking with the server..."
ANSWERS = {
    Probe.ACCEPTED: "The server accepted the token.",
    Probe.OFF: (
        "Your Evertold answered, but writing down recordings is off there. Turn it on in the "
        "admin screen, and check the server has a Transcriber token. Then try again."
    ),
    Probe.REJECTED: (
        "The server did not accept the token. Copy the whole Transcriber token from the server's "
        "settings and try again."
    ),
    Probe.THROTTLED: (
        "The server has had too many wrong tries and is not answering for now. Wait an hour, "
        "then try again."
    ),
    Probe.NOT_EVERTOLD: (
        "Something answered at that address, but it is not your Evertold. Check the address: it "
        "is the one your family opens in the browser."
    ),
    Probe.UNREACHABLE: (
        "Nothing answered at that address. Check the spelling, that this PC is online and that "
        "your Evertold is running."
    ),
}
NOT_SAVED = "Nothing was saved. Run setup again when you have the address and the token."
UNCHANGED = "Stopped. Nothing was changed."
SAVED = "Settings saved."
FETCHING = (
    "Getting the speech model ({model}). It can be up to 3 GB and take a long time. Nothing "
    "will move on the screen: please leave this window open."
)
TRYING = "Trying the graphics card..."
FETCH_FAILED = "The speech model could not be downloaded: {kind}: {error}"
ENGINE_FAILED = "The graphics card could not run the model: {kind}: {error}"
TRY_MEDIUM = "To use a smaller model, run setup again with --model medium."
RUN_AGAIN = "Your settings are saved. Fix the problem and run setup again to continue."
INTERRUPTED = "Stopped. Your settings are saved; run setup again to continue."
READY_TO_GO = "Everything works."

NOTHING_SAVED = "Nothing is set up on this PC yet. Run: evertold-transcriber setup"
ADDRESS_LINE = "Address: {url}"
SERVER_LINE = "Server: {answer}"
MODEL_LINE = "Model: {model} ({compute}), files {state}"
FILES_PRESENT = "present"
FILES_MISSING = "missing. Run setup to download them."
CARD_LINE = "Graphics card: {text}"
CARD_READY = "ready"
CARD_NUMBERS = " (load {load:.0f} %, limit {limit:g} %; {free} MiB free, a job needs {need} MiB)"
BUSY_ADVICE = (
    ". If it says this while nobody uses the PC and no recording is being written down, raise "
    'the limit: in {path} add the line "TRANSCRIBER_BUSY_PERCENT": "30", (quotes included; '
    "a higher number if needed), then run the install command again."
)


def detect_card() -> tuple[int, set[str]] | None:
    """The card's total memory in MiB and the precisions it can compute in, or None."""
    reading = windows.read_card()
    if reading is None:
        return None
    disable_vendor_telemetry()
    try:
        import ctranslate2
    except ImportError:
        return None
    if ctranslate2.get_cuda_device_count() == 0:
        return None
    return reading.total_mib, set(ctranslate2.get_supported_compute_types("cuda"))


def _download(cfg: WorkerConfig, *, local_files_only: bool) -> Path:
    # Both before the import: the libraries read them when they load.
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    disable_vendor_telemetry()
    # Its warnings (symlinks, anonymous downloads) are for developers and alarm everyone else.
    os.environ.setdefault("HF_HUB_VERBOSITY", "error")
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    from faster_whisper.utils import download_model

    return Path(
        download_model(cfg.model, cache_dir=cfg.model_dir, local_files_only=local_files_only)
    )


def fetch_model(cfg: WorkerConfig) -> None:
    """Download the model's files. Resumes, and is quick when they are already there."""
    _download(cfg, local_files_only=False)


def has_model(cfg: WorkerConfig) -> bool:
    """Are the model's files on this PC? Never downloads."""
    try:
        # An interrupted download leaves the folder behind, without the weights.
        return (_download(cfg, local_files_only=True) / "model.bin").is_file()
    except Exception:  # not there, an unknown name, or no engine installed
        return False


def try_engine(cfg: WorkerConfig) -> None:
    """Load the model and run it once, in this process: it ends with the command."""
    WhisperEngine(cfg).warm_up()


def card_text(cfg: WorkerConfig) -> str:
    """Whether the card is free right now, and the numbers that say why."""
    card = windows.read_card()
    need = needed_mib(cfg.model, cfg.compute_type)
    gate = Gate(
        need,
        busy_percent=cfg.busy_percent,
        read_card=lambda: card,  # one reading: the verdict and the numbers must agree
        full_screen=windows.full_screen_program,
        on_battery=windows.on_battery,
    )
    reason = gate.busy_reason()
    text = reason or CARD_READY
    if card is not None:
        text += CARD_NUMBERS.format(
            load=card.load_percent, limit=cfg.busy_percent, free=card.free_mib, need=need
        )
    if reason == BUSY:
        home = home_dir(os.environ)
        text += BUSY_ADVICE.format(path=home / "settings.json" if home else "settings.json")
    return text


@dataclass(frozen=True)
class Edges:
    """Everything that touches the outside, so tests can replace it."""

    ask: Callable[[str], str] = input
    ask_secret: Callable[[str], str] = getpass.getpass
    say: Callable[[str], None] = print
    probe: Callable[[str, str], Probe] = probe_server
    detect: Callable[[], tuple[int, set[str]] | None] = detect_card
    fetch_model: Callable[[WorkerConfig], None] = fetch_model
    has_model: Callable[[WorkerConfig], bool] = has_model
    try_engine: Callable[[WorkerConfig], None] = try_engine


def _saved_or_nothing(home: Path) -> dict[str, str]:
    try:
        return load_saved(home)
    except SystemExit:  # damaged: setup is how it gets repaired
        return {}


def _choose(args: argparse.Namespace, edges: Edges) -> tuple[str, str] | None:
    """The model and precision for this PC; None, after saying why, when it cannot do it."""
    found = edges.detect()
    if found is None:
        edges.say(NO_CARD)
    else:
        total_mib, supported = found
        choice = choose_model(total_mib, supported)
        if isinstance(choice, tuple):
            model, compute_type = choice
            return args.model or model, args.compute_type or compute_type
        if choice is Unfit.TOO_OLD:
            edges.say(TOO_OLD)
        else:
            edges.say(TOO_SMALL.format(gb=round(total_mib / 1024)))
    edges.say(ALTERNATIVES)
    return None


def _ask_server(
    args: argparse.Namespace, saved: Mapping[str, str], edges: Edges
) -> tuple[str, str] | None:
    """Ask until the server accepts an address and token; None when it never does."""
    default_url = args.url or saved.get(_URL_KEY, "")
    saved_token = saved.get(TOKEN_KEY, "")
    for _ in range(_ROUNDS):
        keep = KEEP_ADDRESS.format(url=default_url) if default_url else ""
        url = edges.ask(ASK_ADDRESS.format(keep=keep)).strip() or default_url
        keep = KEEP_TOKEN if saved_token else ""
        token = edges.ask_secret(ASK_TOKEN.format(keep=keep)).strip() or saved_token
        # Before `load_config`: its message would not say how to paste.
        if any(ord(char) < 32 for char in token):
            edges.say(PASTE_HINT)
            continue
        try:
            cfg = load_config([], {**saved, _URL_KEY: url, TOKEN_KEY: token})
        except SystemExit as exc:
            edges.say(str(exc))
            continue
        edges.say(CHECKING)
        answer = edges.probe(cfg.base_url, cfg.token)
        edges.say(ANSWERS[answer])
        if answer is Probe.ACCEPTED:
            return cfg.base_url, cfg.token
        if answer is Probe.THROTTLED:
            break
        if answer in (Probe.OFF, Probe.REJECTED):
            default_url = cfg.base_url  # the address is right: do not ask for it twice
    edges.say(NOT_SAVED)
    return None


def _prove(home: Path, edges: Edges) -> int:
    """Fetch the saved model and run it once."""
    cfg = load_config([], load_saved(home))
    edges.say(FETCHING.format(model=cfg.model))
    failed = FETCH_FAILED
    try:
        edges.fetch_model(cfg)
        failed = ENGINE_FAILED
        edges.say(TRYING)
        edges.try_engine(cfg)
    except KeyboardInterrupt:
        edges.say(INTERRUPTED)
        return 1
    except (Exception, SystemExit) as exc:  # SystemExit: the engine is not installed
        edges.say(failed.format(kind=type(exc).__name__, error=exc))
        if "memory" in f"{type(exc).__name__} {exc}".lower() and cfg.model != "medium":
            edges.say(TRY_MEDIUM)
        edges.say(RUN_AGAIN)
        return 1
    edges.say(READY_TO_GO)
    return 0


def setup(args: argparse.Namespace, home: Path | None, edges: Edges = Edges()) -> int:
    """Ask, check with the server, save, fetch the model, try the card. Returns the exit code."""
    if home is None:
        edges.say(WINDOWS_ONLY)
        return 1
    saved = _saved_or_nothing(home)
    # A flag asks for a change, so it is never skipped.
    changes = args.url or args.model or args.compute_type
    if args.if_needed and not changes and saved.get(_URL_KEY) and saved.get(TOKEN_KEY):
        return _prove(home, edges)

    choice = _choose(args, edges)  # before any question: no point asking on an unfit PC
    if choice is None:
        return 1
    try:
        accepted = _ask_server(args, saved, edges)
    except (KeyboardInterrupt, EOFError):
        edges.say(UNCHANGED)
        return 1
    if accepted is None:
        return 1

    url, token = accepted
    model, compute_type = choice
    values = {
        **saved,
        _URL_KEY: url,
        "WHISPER_MODEL": model,
        "WHISPER_DEVICE": "cuda",
        "WHISPER_COMPUTE_TYPE": compute_type,
        # A model folder makes the engine load local files only: the installed worker never
        # contacts the model host.
        "WHISPER_MODEL_DIR": str(home / "models"),
    }
    values.pop(TOKEN_KEY, None)
    save(home, values, token)
    edges.say(SAVED)
    return _prove(home, edges)


def check(
    home: Path | None,
    env: Mapping[str, str],
    edges: Edges = Edges(),
    card_text: Callable[[WorkerConfig], str] = card_text,
) -> int:
    """Report on the server, the model files and the card. Does not load the model, so it is
    safe during a game. Returns 0 only when the server accepts us and the files are there."""
    try:
        values = {**load_saved(home), **env}
        if home is not None and not values.get(_URL_KEY):
            edges.say(NOTHING_SAVED)
            return 1
        cfg = load_config([], values)
    except SystemExit as exc:
        edges.say(str(exc))
        return 1
    edges.say(ADDRESS_LINE.format(url=cfg.base_url))
    answer = edges.probe(cfg.base_url, cfg.token)
    edges.say(SERVER_LINE.format(answer=ANSWERS[answer]))
    present = edges.has_model(cfg)
    state = FILES_PRESENT if present else FILES_MISSING
    edges.say(MODEL_LINE.format(model=cfg.model, compute=cfg.compute_type, state=state))
    edges.say(CARD_LINE.format(text=card_text(cfg)))
    return 0 if answer is Probe.ACCEPTED and present else 1
