from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

from evertold_transcriber import pc_setup, windows
from evertold_transcriber.client import Probe
from evertold_transcriber.config import WorkerConfig, parse_args
from evertold_transcriber.gate import BUSY, UNREADABLE
from evertold_transcriber.saved import TOKEN_KEY, load_saved, save
from evertold_transcriber.windows import CardReading

URL = "https://family.example"
TOKEN = "s3cret-" * 6
FITS = (8192, {"int8_float16", "int8_float32"})


@dataclass
class Person:
    """Answers the questions and records everything said."""

    probes: list[Probe] = field(default_factory=lambda: [Probe.ACCEPTED])
    token: str = TOKEN
    card: tuple[int, set[str]] | None = FITS
    present: bool = True
    engine_error: Exception | None = None
    said: list[str] = field(default_factory=list)
    asked: list[str] = field(default_factory=list)
    probed: int = 0
    fetched: list[WorkerConfig] = field(default_factory=list)
    tried: list[WorkerConfig] = field(default_factory=list)
    on_probe: list[dict[str, str]] = field(default_factory=list)
    home: Path | None = None

    def _ask(self, prompt: str) -> str:
        self.asked.append(prompt)
        return URL

    def _secret(self, prompt: str) -> str:
        self.asked.append(prompt)
        return self.token

    def _probe(self, url: str, token: str) -> Probe:
        self.on_probe.append(pc_setup._saved_or_nothing(self.home))
        answer = self.probes[min(self.probed, len(self.probes) - 1)]
        self.probed += 1
        return answer

    def _try(self, cfg: WorkerConfig) -> None:
        self.tried.append(cfg)
        if self.engine_error:
            raise self.engine_error

    def edges(self) -> pc_setup.Edges:
        return pc_setup.Edges(
            ask=self._ask,
            ask_secret=self._secret,
            say=self.said.append,
            probe=self._probe,
            detect=lambda: self.card,
            fetch_model=self.fetched.append,
            has_model=lambda _: self.present,
            try_engine=self._try,
        )


def _setup(home: Path, person: Person, *flags: str) -> int:
    person.home = home
    return pc_setup.setup(parse_args(["setup", *flags]), home, person.edges())


def _saved(home: Path, **extra: str) -> None:
    save(
        home,
        {
            "EVERTOLD_TRANSCRIBER_URL": URL,
            "WHISPER_MODEL": "medium",
            "WHISPER_DEVICE": "cuda",
            **extra,
        },
        TOKEN,
    )


def test_setup_saves_only_after_acceptance(tmp_path: Path) -> None:
    person = Person(probes=[Probe.REJECTED, Probe.ACCEPTED])
    assert _setup(tmp_path, person) == 0
    assert person.on_probe == [{}, {}]
    values = load_saved(tmp_path)
    assert values == {
        "EVERTOLD_TRANSCRIBER_URL": URL,
        "WHISPER_MODEL": "large-v3",
        "WHISPER_DEVICE": "cuda",
        "WHISPER_COMPUTE_TYPE": "int8_float16",
        "WHISPER_MODEL_DIR": str(tmp_path / "models"),
        TOKEN_KEY: TOKEN,
    }
    assert [cfg.model_dir for cfg in person.tried] == [str(tmp_path / "models")]


def test_setup_gives_up_after_three_rounds(tmp_path: Path) -> None:
    person = Person(probes=[Probe.REJECTED])
    assert _setup(tmp_path, person) == 1
    assert person.probed == 3
    assert load_saved(tmp_path) == {}


def test_setup_stops_when_throttled(tmp_path: Path) -> None:
    person = Person(probes=[Probe.THROTTLED])
    assert _setup(tmp_path, person) == 1
    assert person.probed == 1
    assert load_saved(tmp_path) == {}


def test_setup_control_character_is_not_sent(tmp_path: Path) -> None:
    person = Person(token="\x16")
    assert _setup(tmp_path, person) == 1
    assert pc_setup.PASTE_HINT in person.said
    assert person.probed == 0


@pytest.mark.parametrize(
    ("card", "text"),
    [
        (None, pc_setup.NO_CARD),
        ((12288, {"float32"}), pc_setup.TOO_OLD),
        ((2048, {"int8_float32"}), pc_setup.TOO_SMALL.format(gb=2)),
    ],
)
def test_setup_unfit_pc_asks_nothing(
    tmp_path: Path, card: tuple[int, set[str]] | None, text: str
) -> None:
    person = Person(card=card)
    assert _setup(tmp_path, person) == 1
    assert person.asked == []
    assert person.said == [text, pc_setup.ALTERNATIVES]
    assert "memory" not in pc_setup.TOO_OLD


def test_setup_if_needed_skips_questions(tmp_path: Path) -> None:
    _saved(tmp_path)
    person = Person(card=None)  # detection is not run either
    assert _setup(tmp_path, person, "--if-needed") == 0
    assert person.asked == []
    assert len(person.fetched) == len(person.tried) == 1


def test_setup_engine_failure_keeps_settings(tmp_path: Path) -> None:
    person = Person(engine_error=RuntimeError("CUDA failed with error out of memory"))
    assert _setup(tmp_path, person) == 1
    assert load_saved(tmp_path)[TOKEN_KEY] == TOKEN
    assert pc_setup.TRY_MEDIUM in person.said
    assert any("RuntimeError: CUDA failed" in line for line in person.said)


def test_setup_keeps_other_saved_settings(tmp_path: Path) -> None:
    _saved(tmp_path, WHISPER_LANGUAGE="de", TRANSCRIBER_BUSY_PERCENT="30")
    assert _setup(tmp_path, Person()) == 0
    values = load_saved(tmp_path)
    assert values["WHISPER_LANGUAGE"] == "de"
    assert values["TRANSCRIBER_BUSY_PERCENT"] == "30"


def test_setup_repairs_damaged_settings(tmp_path: Path) -> None:
    (tmp_path / "settings.json").write_text("{", encoding="utf-8")
    assert _setup(tmp_path, Person(), "--if-needed") == 0
    assert load_saved(tmp_path)[TOKEN_KEY] == TOKEN


def test_token_never_shown(tmp_path: Path) -> None:
    person = Person(probes=[Probe.REJECTED, Probe.ACCEPTED])
    _setup(tmp_path, person)
    pc_setup.check(tmp_path, {}, person.edges(), card_text=lambda _: "ready")
    assert not any(TOKEN in line for line in [*person.said, *person.asked])


@pytest.mark.parametrize(
    ("answer", "present", "card", "code"),
    [
        (Probe.ACCEPTED, True, "ready", 0),
        (Probe.REJECTED, True, "ready", 1),
        (Probe.ACCEPTED, False, "ready", 1),
        (Probe.ACCEPTED, True, BUSY, 0),
    ],
)
def test_check_exit_code(
    tmp_path: Path, answer: Probe, present: bool, card: str, code: int
) -> None:
    _saved(tmp_path)
    person = Person(probes=[answer], present=present, home=tmp_path)
    assert pc_setup.check(tmp_path, {}, person.edges(), card_text=lambda _: card) == code
    assert person.tried == []


def test_card_text_shows_load_and_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(windows, "on_battery", lambda: False)
    monkeypatch.setattr(windows, "full_screen_program", lambda: False)
    monkeypatch.setattr(windows, "read_card", lambda: CardReading(7000, 8192, 22.0))
    cfg = WorkerConfig(base_url=URL, token=TOKEN, model="medium", compute_type="int8_float16")
    text = pc_setup.card_text(cfg)
    assert "load 22 %" in text
    assert "limit 15 %" in text
    assert "TRANSCRIBER_BUSY_PERCENT" in text

    monkeypatch.setattr(windows, "read_card", lambda: None)
    assert pc_setup.card_text(cfg) == UNREADABLE


def test_model_files_are_downloaded_by_fetch_only_and_need_the_weights(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for switch in ("HF_HUB_DISABLE_TELEMETRY", "ORT_DISABLE_TELEMETRY"):
        monkeypatch.setenv(switch, "0")
    calls: list[tuple[str, str | None, bool, str, str]] = []

    def download_model(model: str, *, cache_dir: str | None, local_files_only: bool) -> str:
        switches = os.environ["HF_HUB_DISABLE_TELEMETRY"], os.environ["ORT_DISABLE_TELEMETRY"]
        calls.append((model, cache_dir, local_files_only, *switches))
        if model == "unknown":
            raise ValueError("Invalid model size")
        return str(tmp_path)

    monkeypatch.setitem(sys.modules, "faster_whisper", ModuleType("faster_whisper"))
    utils = SimpleNamespace(download_model=download_model)
    monkeypatch.setitem(sys.modules, "faster_whisper.utils", utils)
    cfg = WorkerConfig(base_url=URL, token=TOKEN, model="medium", model_dir="models")

    assert pc_setup.has_model(cfg) is False  # the folder an interrupted download leaves
    (tmp_path / "model.bin").touch()
    assert pc_setup.has_model(cfg) is True
    assert pc_setup.has_model(replace(cfg, model="unknown")) is False
    pc_setup.fetch_model(cfg)
    assert [call[2] for call in calls] == [True, True, True, False]
    assert calls[-1] == ("medium", "models", False, "1", "1")


@pytest.mark.parametrize(
    ("reading", "library", "expected"),
    [
        (None, (1, ["int8_float16"]), None),
        (CardReading(7000, 8192, 0.0), None, None),  # engine not installed
        (CardReading(7000, 8192, 0.0), (0, []), None),  # no usable CUDA device
        (CardReading(7000, 8192, 0.0), (1, ["int8_float16"]), (8192, {"int8_float16"})),
    ],
)
def test_detect_card(
    monkeypatch: pytest.MonkeyPatch,
    reading: CardReading | None,
    library: tuple[int, list[str]] | None,
    expected: tuple[int, set[str]] | None,
) -> None:
    monkeypatch.setenv("ORT_DISABLE_TELEMETRY", "0")
    monkeypatch.setattr(windows, "read_card", lambda: reading)
    fake = library and SimpleNamespace(
        get_cuda_device_count=lambda: library[0],
        get_supported_compute_types=lambda _: library[1],
    )
    monkeypatch.setitem(sys.modules, "ctranslate2", fake)  # None makes the import fail
    assert pc_setup.detect_card() == expected


@pytest.mark.parametrize("stop", [KeyboardInterrupt, EOFError])
def test_setup_stopped_at_a_question_changes_nothing(
    tmp_path: Path, stop: type[BaseException]
) -> None:
    _saved(tmp_path)
    before = load_saved(tmp_path)
    person = Person()

    def interrupt(prompt: str) -> str:
        raise stop

    edges = replace(person.edges(), ask_secret=interrupt)
    assert pc_setup.setup(parse_args(["setup"]), tmp_path, edges) == 1
    assert person.said == [pc_setup.UNCHANGED]
    assert load_saved(tmp_path) == before


def test_setup_if_needed_with_a_flag_still_asks(tmp_path: Path) -> None:
    _saved(tmp_path)
    person = Person()
    assert _setup(tmp_path, person, "--if-needed", "--model", "medium") == 0
    assert len(person.asked) == 2
    assert load_saved(tmp_path)["WHISPER_MODEL"] == "medium"


def test_setup_rejected_token_keeps_the_typed_address_as_default(tmp_path: Path) -> None:
    person = Person(probes=[Probe.REJECTED, Probe.ACCEPTED], home=tmp_path)
    typed = iter([URL, ""])
    edges = replace(person.edges(), ask=lambda _: next(typed))
    assert pc_setup.setup(parse_args(["setup"]), tmp_path, edges) == 0
    assert load_saved(tmp_path)["EVERTOLD_TRANSCRIBER_URL"] == URL


@pytest.mark.parametrize(
    ("settings", "message"),
    [("{}", pc_setup.NOTHING_SAVED), ("{", "damaged")],
)
def test_check_without_usable_settings_does_not_probe(
    tmp_path: Path, settings: str, message: str
) -> None:
    (tmp_path / "settings.json").write_text(settings, encoding="utf-8")
    person = Person(home=tmp_path)
    assert pc_setup.check(tmp_path, {}, person.edges()) == 1
    assert len(person.said) == 1
    assert message in person.said[0]
    assert person.probed == 0
